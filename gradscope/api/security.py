import json
from typing import Any, Optional
from fastapi import Body, Request
from ..authorization.dependencies import require_global_admin, require_authenticated
from ..storage import Storage
from ..repositories import get_security_domain_repository


def create_security_router(APIRouter: Any, HTTPException: Any):
    router = APIRouter(prefix="/admin/security", tags=["enterprise-security"])

    @router.get("/audit")
    async def search_audit(request: Request, action: Optional[str] = None, actor_id: Optional[str] = None, organization_id: Optional[str] = None, limit: int = 100):
        require_global_admin(request); rows = Storage.list_audit_events(actor_id=actor_id, organization_id=organization_id, limit=min(max(limit,1),1000)); return [r for r in rows if not action or r.get("action") == action]

    @router.get("/api-keys")
    async def api_keys(request: Request):
        require_global_admin(request); return [{"key_id":r[0],"owner_id":r[1],"name":r[2],"key_type":r[3],"scopes":json.loads(r[4] or "[]"),"organization_id":r[5],"created_at":r[6],"last_used_at":r[7],"expires_at":r[8],"revoked_at":r[9],"created_by":r[10]} for r in get_security_domain_repository().list_api_keys()]

    @router.get("/service-accounts")
    async def service_accounts(request: Request):
        require_global_admin(request); return [{"service_id":r[0],"name":r[1],"scopes":json.loads(r[3] or "[]"),"organization_id":r[4],"expires_at":r[5],"revoked_at":r[6]} for r in get_security_domain_repository().list_service_keys()]

    @router.get("/sessions")
    async def sessions(request: Request):
        require_global_admin(request)
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from ..repositories import get_security_repository
            return get_security_repository().list_sessions()
        return Storage.list_sessions()

    @router.delete("/sessions/{session_id}")
    async def revoke_session(session_id: str, request: Request):
        require_global_admin(request)
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from ..repositories import get_security_repository
            changed = get_security_repository().revoke_session(session_id)
        else: changed = Storage.revoke_session(session_id)
        if not changed: raise HTTPException(status_code=404, detail="session not found")
        return {"revoked": True, "session_id": session_id}

    @router.get("/policies/{organization_id}")
    async def get_policy(organization_id: str, request: Request):
        require_global_admin(request)
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_security_repository
            return get_security_repository().get_policy(organization_id)
        return Storage.get_security_policy(organization_id)

    @router.put("/policies/{organization_id}")
    async def set_policy(organization_id: str, body: dict = Body(...), request: Request = None):
        require_global_admin(request); days=int(body.get("retention_days",365)); mode=body.get("encryption_mode","managed"); ips=body.get("allowed_ips",[])
        if days < 1 or days > 3650 or mode not in {"managed","customer_managed","disabled"} or not isinstance(ips,list): raise HTTPException(status_code=400,detail="invalid security policy")
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_security_repository
            return get_security_repository().set_policy(organization_id,days,mode,ips,request.state.user["user_id"])
        return Storage.set_security_policy(organization_id,days,mode,ips,request.state.user["user_id"])

    return router
