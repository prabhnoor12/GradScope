from typing import Any
from fastapi import Request
from ..auth import create_user, rotate_api_key, create_service_account
from ..storage import Storage
from ..repositories import get_identity_domain_repository, get_audit_repository
from ..authorization.dependencies import require_global_admin, require_authenticated


def create_auth_router(APIRouter: Any, HTTPException: Any):
    from .schemas import UserCreate, ServiceAccountCreate
    router = APIRouter(prefix="/auth", tags=["auth"])

    @router.post("/users")
    async def add_user(body: UserCreate, request: Request):
        require_global_admin(request)
        try:
            created = create_user(body.username, body.role)
            from ..audit import record
            record("user.created", actor_id=request.state.user["user_id"], resource_type="user", resource_id=created["user_id"], metadata={"role": created["role"]})
            return created
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("/users")
    async def users(request: Request):
        require_global_admin(request)
        return [{"user_id": r[0], "username": r[1], "role": r[2], "created_at": r[3]} for r in get_identity_domain_repository().list_users()]

    @router.get("/audit")
    async def audit_events(request: Request, limit: int = 100, organization_id: str = None):
        require_global_admin(request)
        return get_audit_repository().list(organization_id=organization_id, limit=limit)

    @router.get("/keys")
    async def api_keys(request: Request):
        user = require_authenticated(request)
        rows = get_identity_domain_repository().list_api_keys() if user.get("role") in {"admin", "global_admin"} else get_identity_domain_repository().list_api_keys(owner_id=user["user_id"])
        return [{"key_id": k, "owner_id": owner, "name": name, "key_type": typ, "scopes": __import__("json").loads(scopes or "[]"), "organization_id": org, "created_at": created, "last_used_at": last, "expires_at": expires, "revoked_at": revoked, "created_by": creator} for k, owner, name, typ, scopes, org, created, last, expires, revoked, creator in rows]

    @router.delete("/keys/{key_id}")
    async def revoke_api_key(key_id: str, request: Request):
        user = require_authenticated(request)
        row = get_identity_domain_repository().find_api_key(key_id)
        if row is None or (row[1] != user["user_id"] and user.get("role") not in {"admin", "global_admin"}):
            raise HTTPException(status_code=404, detail="API key not found")
        if not get_identity_domain_repository().revoke_api_key(key_id):
            raise HTTPException(status_code=404, detail="API key not found")
        from ..audit import record
        record("api_key.revoked", actor_id=user["user_id"], resource_type="api_key", resource_id=key_id)
        return {"revoked": True, "key_id": key_id}

    @router.post("/service-accounts")
    async def add_service_account(body: ServiceAccountCreate, request: Request):
        require_global_admin(request)
        try:
            created = create_service_account(body.name, body.scopes, body.org_id, body.expires_at)
            from ..audit import record
            record("service_account.created", actor_id=request.state.user["user_id"], resource_type="service_account", resource_id=created["service_id"], organization_id=body.org_id, metadata={"scopes": body.scopes})
            return created
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.delete("/service-accounts/{service_id}")
    async def revoke_service_account(service_id: str, request: Request):
        require_global_admin(request)
        if not Storage.revoke_service_account(service_id):
            raise HTTPException(status_code=404, detail="service account not found")
        from ..audit import record
        record("service_account.revoked", actor_id=request.state.user["user_id"], resource_type="service_account", resource_id=service_id)
        return {"revoked": True, "service_id": service_id}

    @router.post("/me/rotate-key")
    async def rotate_my_key(request: Request):
        user = require_authenticated(request)
        api_key = rotate_api_key(user["user_id"])
        if api_key is None:
            raise HTTPException(status_code=404, detail="user not found")
        from ..audit import record
        record("api_key.rotated", actor_id=user["user_id"], resource_type="user", resource_id=user["user_id"])
        return {"user_id": user["user_id"], "api_key": api_key}

    @router.post("/users/{user_id}/rotate-key")
    async def rotate_user_key(user_id: str, request: Request):
        require_global_admin(request)
        api_key = rotate_api_key(user_id)
        if api_key is None:
            raise HTTPException(status_code=404, detail="user not found")
        from ..audit import record
        record("api_key.rotated", actor_id=request.state.user["user_id"], resource_type="user", resource_id=user_id)
        return {"user_id": user_id, "api_key": api_key}

    @router.delete("/users/{user_id}")
    async def delete_user(user_id: str, request: Request):
        require_global_admin(request)
        if user_id == "admin":
            raise HTTPException(status_code=400, detail="admin user cannot be deleted")
        if not get_identity_domain_repository().delete_user(user_id):
            raise HTTPException(status_code=404, detail="user not found")
        from ..audit import record
        record("user.deleted", actor_id=request.state.user["user_id"], resource_type="user", resource_id=user_id)
        return {"deleted": True, "user_id": user_id}

    return router
