from typing import Any
from urllib.parse import urlparse
from fastapi import Body, Request
from ..authorization.dependencies import require_global_admin
from ..repositories import get_integration_repository

def create_integrations_router(APIRouter: Any, HTTPException: Any):
    router=APIRouter(prefix="/admin/integrations",tags=["integrations"])
    def valid_endpoint(value):
        parsed=urlparse(value or "")
        return parsed.scheme in {"https"} and bool(parsed.netloc) and parsed.hostname not in {"localhost","127.0.0.1","::1"}
    @router.get("")
    async def list_integrations(request: Request, organization_id: str=None):
        require_global_admin(request); return get_integration_repository().list_integrations(organization_id)
    @router.post("")
    async def create_integration(body: dict=Body(...), request: Request=None):
        require_global_admin(request); provider=body.get("provider"); endpoint=body.get("endpoint")
        if provider not in {"webhook","slack","teams","pagerduty","jira"} or not valid_endpoint(endpoint): raise HTTPException(status_code=400,detail="provider or HTTPS endpoint is invalid")
        import uuid
        integration_id="int_"+uuid.uuid4().hex[:20]; repo=get_integration_repository(); repo.storage.create_integration(integration_id,body.get("organization_id"),provider,endpoint,body.get("event_types",[])) if hasattr(repo,"storage") else None; return {"integration_id":integration_id,"provider":provider,"organization_id":body.get("organization_id"),"enabled":True}
    @router.post("/test")
    async def test_integration(body: dict=Body(...), request: Request=None):
        require_global_admin(request)
        from ..integrations.providers import SENDERS
        if body.get("provider") not in SENDERS or not valid_endpoint(body.get("endpoint")): raise HTTPException(status_code=400,detail="invalid integration")
        try: SENDERS[body["provider"]](body["endpoint"],{"event_type":"integration.test","incident_id":None,"url":""})
        except Exception as exc: raise HTTPException(status_code=502,detail="integration delivery failed") from exc
        return {"ok":True}
    return router
