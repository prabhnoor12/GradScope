"""Project-scoped event ingestion and event search endpoints."""
from __future__ import annotations

from typing import Any, Dict, Optional


def create_events_router(APIRouter: Any, HTTPException: Any):
    from fastapi import Request
    from ..repositories.factory import get_event_repository
    from ..authorization.dependencies import require_org_permission

    router = APIRouter(prefix="/api/v1", tags=["events"])

    @router.post("/organizations/{org_id}/projects/{project_id}/event-keys")
    async def create_event_key(org_id: str, project_id: str, request: Request, body: Optional[Dict[str, Any]] = None):
        require_org_permission(request, org_id, "projects:manage", project_id=project_id)
        body = body or {}
        return get_event_repository().create_project_key(org_id, project_id, str(body.get("name") or "default"))

    @router.post("/projects/{project_key}/envelope")
    async def ingest_event(project_key: str, request: Request):
        try:
            raw_body = await request.body()
            if len(raw_body) > 2_000_000:
                raise HTTPException(status_code=413, detail="event payload too large")
            import json
            event = json.loads(raw_body)
        except Exception as exc:
            if isinstance(exc, HTTPException): raise
            raise HTTPException(status_code=400, detail="invalid event JSON") from exc
        if not isinstance(event, dict):
            raise HTTPException(status_code=400, detail="event must be an object")
        if not event.get("event_type") or len(str(event.get("event_type"))) > 64:
            raise HTTPException(status_code=400, detail="event_type is required")
        try:
            return get_event_repository().ingest(event, project_key)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail="invalid project key") from exc

    @router.delete("/organizations/{org_id}/event-keys/{project_key_id}")
    async def revoke_event_key(org_id: str, project_key_id: str, request: Request):
        require_org_permission(request, org_id, "projects:manage")
        if not get_event_repository().revoke_project_key(project_key_id, org_id):
            raise HTTPException(status_code=404, detail="event key not found")
        return {"revoked": True, "project_key_id": project_key_id}

    @router.get("/organizations/{org_id}/events")
    async def list_events(org_id: str, request: Request, project_id: Optional[str] = None, limit: int = 100):
        require_org_permission(request, org_id, "runs:read", project_id=project_id)
        user = getattr(request.state, "user", None) or {}
        return get_event_repository().list_events(user.get("user_id"), org_id, project_id, limit)

    @router.post("/organizations/{org_id}/projects/{project_id}/releases")
    async def create_release(org_id: str, project_id: str, request: Request, body: Dict[str, Any]):
        require_org_permission(request, org_id, "projects:manage", project_id=project_id)
        body = dict(body); body.update({"organization_id": org_id, "project_id": project_id})
        return get_event_repository().create_release(body)

    @router.get("/organizations/{org_id}/projects/{project_id}/releases")
    async def list_releases(org_id: str, project_id: str, request: Request, limit: int = 100):
        require_org_permission(request, org_id, "projects:read", project_id=project_id)
        return get_event_repository().list_releases(org_id, project_id, limit)

    @router.post("/organizations/{org_id}/projects/{project_id}/deployments")
    async def create_deployment(org_id: str, project_id: str, request: Request, body: Dict[str, Any]):
        require_org_permission(request, org_id, "projects:manage", project_id=project_id)
        body = dict(body); body.update({"organization_id": org_id, "project_id": project_id})
        return get_event_repository().create_deployment(body)

    @router.get("/organizations/{org_id}/projects/{project_id}/traces/{trace_id}")
    async def get_trace(org_id: str, project_id: str, trace_id: str, request: Request):
        require_org_permission(request, org_id, "runs:read", project_id=project_id)
        return get_event_repository().list_trace(org_id, project_id, trace_id)

    return router
