"""FastAPI adapters for the framework-neutral authorization policies."""

from typing import Any, Callable

from fastapi import Request

from .policies import has_org_permission, is_global_admin
from .permissions import has_permission


def require_authenticated(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise _http_error(401, "authentication required")
    return user


def require_permission_for(request: Request, permission: str) -> dict:
    user = require_authenticated(request)
    if not has_permission(user, permission):
        from ..audit import record
        record("authorization.denied", actor_id=user.get("user_id"), metadata={"permission": permission, "path": request.url.path}, ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))
        raise _http_error(403, f"permission required: {permission}")
    return user


def require_global_admin(request: Request) -> dict:
    user = require_authenticated(request)
    if not is_global_admin(user):
        from ..audit import record
        record("authorization.denied", actor_id=user.get("user_id"), metadata={"permission": "global_admin", "path": request.url.path}, ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))
        raise _http_error(403, "global administrator permission required")
    return user


def require_org_permission(
    request: Request,
    org_id: str,
    permission: str,
    team_id: str = None,
    project_id: str = None,
) -> dict:
    user = require_authenticated(request)
    if not has_org_permission(user, org_id, permission, team_id=team_id, project_id=project_id):
        from ..audit import record
        record("authorization.denied", actor_id=user.get("user_id"), organization_id=org_id, metadata={"permission": permission, "path": request.url.path}, ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))
        raise _http_error(403, f"permission required: {permission}")
    return user


def _http_error(status_code: int, detail: str):
    from fastapi import HTTPException

    return HTTPException(status_code=status_code, detail=detail)


def permission_dependency(permission: str) -> Callable[[Request], dict]:
    def dependency(request: Request) -> dict:
        return require_permission_for(request, permission)

    return dependency
