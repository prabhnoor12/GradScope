from typing import Any, Optional
import os
from urllib.parse import urlparse
from fastapi import Body, Header, Request
from fastapi.responses import RedirectResponse, PlainTextResponse

from ..auth import create_user
from ..enterprise_identity import claims_to_identity, provider_config, scim_user, map_groups_to_role, saml_request, issue_session, verify_session, persist_session
from ..authorization.dependencies import require_global_admin
from ..storage import Storage
from ..repositories import get_identity_domain_repository


def create_enterprise_identity_router(APIRouter: Any, HTTPException: Any):
    router = APIRouter(prefix="/auth/enterprise", tags=["enterprise-identity"])
    identity_repo = get_identity_domain_repository()

    def safe_return_url(value: Optional[str]) -> str:
        candidate = value or os.environ.get("GRADSCOPE_SAML_RETURN_URL", "/")
        parsed = urlparse(candidate)
        if parsed.scheme or parsed.netloc or not candidate.startswith("/") or candidate.startswith("//"):
            return "/"
        return candidate

    @router.get("/saml/metadata")
    async def saml_metadata(request: Request):
        try:
            auth = saml_request(request)
            return PlainTextResponse(auth.get_metadata(), media_type="application/xml")
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    @router.get("/saml/login")
    async def saml_login(request: Request):
        try:
            auth = saml_request(request)
            return RedirectResponse(auth.login(return_to=safe_return_url(None)))
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc))

    @router.post("/saml/acs")
    async def saml_acs(request: Request):
        try:
            form = await request.form()
            SAMLResponse = form.get("SAMLResponse")
            RelayState = form.get("RelayState")
            if not SAMLResponse:
                raise HTTPException(status_code=400, detail="SAMLResponse is required")
            auth = saml_request(request, {"SAMLResponse": SAMLResponse, "RelayState": RelayState} if RelayState else {"SAMLResponse": SAMLResponse})
            auth.process_response()
            if not auth.is_authenticated():
                raise HTTPException(status_code=401, detail="SAML authentication failed")
            claims = {"sub": auth.get_nameid(), "email": (auth.get_attributes().get(os.environ.get("GRADSCOPE_SAML_EMAIL_ATTRIBUTE", "email")) or [auth.get_nameid()])[0], "groups": (auth.get_attributes().get(os.environ.get("GRADSCOPE_SAML_GROUP_ATTRIBUTE", "groups")) or [])}
            identity = claims_to_identity(claims)
            existing = next((u for u in identity_repo.list_users() if u[1].lower() == identity["username"]), None)
            if existing: user = {"user_id": existing[0], "username": existing[1], "role": identity["role"]}
            else:
                created = create_user(identity["username"], identity["role"]); user = {"user_id": created["user_id"], "username": created["username"], "role": created["role"]}
            response = RedirectResponse(safe_return_url(RelayState), status_code=303)
            token = issue_session(user); session = verify_session(token); persist_session(session["session_id"], token, user["user_id"], request.client.host if request.client else None, request.headers.get("user-agent"), session["exp"])
            response.set_cookie("gradscope_session", token, httponly=True, secure=request.url.scheme == "https", samesite="lax", max_age=28800)
            return response
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=401, detail="SAML assertion rejected") from exc

    @router.get("/config")
    async def config(request: Request):
        require_global_admin(request)
        cfg = provider_config()
        return {"enabled": cfg["enabled"], "provider": cfg["provider"], "oidc_configured": bool(cfg["oidc_issuer"] and cfg["oidc_client_id"]), "saml_configured": bool(cfg["saml_metadata_url"]), "scim_enabled": cfg["scim_enabled"], "supported_providers": ["oidc", "saml", "entra", "okta", "google"]}

    @router.post("/claims")
    async def provision_claims(request: Request, claims: dict = Body(...)):
        require_global_admin(request)
        try:
            identity = claims_to_identity(claims)
            existing = next((u for u in identity_repo.list_users() if u[1].lower() == identity["username"]), None)
            if existing:
                return {"user_id": existing[0], "username": existing[1], "role": identity["role"], "groups": identity["groups"], "existing": True}
            created = create_user(identity["username"], identity["role"])
            created.update({"groups": identity["groups"], "external_id": identity["external_id"]})
            return created
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    def require_scim(token: Optional[str]):
        expected = __import__("os").environ.get("GRADSCOPE_SCIM_TOKEN")
        if not provider_config()["scim_enabled"] or not expected or token != f"Bearer {expected}":
            raise HTTPException(status_code=404, detail="SCIM is not enabled")

    @router.get("/scim/v2/Users")
    async def scim_list(authorization: Optional[str] = Header(default=None)):
        require_scim(authorization)
        resources = [scim_user(row[0], row[1], row[2]) for row in identity_repo.list_users()]
        return {"schemas": ["urn:ietf:params:scim:api:messages:2.0:ListResponse"], "totalResults": len(resources), "Resources": resources}

    @router.post("/scim/v2/Users")
    async def scim_create(body: dict = Body(...), authorization: Optional[str] = Header(default=None)):
        require_scim(authorization)
        username = str(body.get("userName") or "").strip().lower()
        active = body.get("active", True)
        groups = [g.get("value") for g in body.get("groups", []) if isinstance(g, dict)]
        if not username or not active:
            raise HTTPException(status_code=400, detail="active userName is required")
        try:
            created = create_user(username, map_groups_to_role(groups))
            return scim_user(created["user_id"], created["username"], created["role"])
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    return router
