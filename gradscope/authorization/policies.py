"""Resource authorization policies shared by API and non-HTTP callers."""

from typing import Any, Dict, Optional

from ..storage import Storage
from ..repositories import get_tenant_repository
from .permissions import GLOBAL_ADMIN_ROLE, has_permission, has_role_permission


def is_global_admin(user: Optional[Dict[str, Any]]) -> bool:
    if not user:
        return False
    return user.get("role") in {"admin", GLOBAL_ADMIN_ROLE} or user.get("global_role") == GLOBAL_ADMIN_ROLE


def can_access_run(user: Optional[Dict[str, Any]], scope: Optional[Dict[str, Any]]) -> bool:
    if user is None or scope is None:
        return False
    tenant = get_tenant_repository()
    if not tenant.scope_exists(scope.get("org_id"), scope.get("team_id"), scope.get("project_id")):
        return False
    if user.get("kind") == "service":
        return user.get("org_id") == scope.get("org_id") and has_permission(user, "runs:read")
    if is_global_admin(user) or user.get("user_id") == scope.get("owner_id"):
        return True
    return tenant.user_can_access_scope(
        user["user_id"], scope.get("org_id"), scope.get("team_id"), scope.get("project_id")
    )


def require_permission(user: Optional[Dict[str, Any]], permission: str) -> None:
    """Raise a plain PermissionError for use outside FastAPI routes."""
    if not has_permission(user, permission):
        raise PermissionError(f"permission required: {permission}")


def require_run_access(user: Optional[Dict[str, Any]], scope: Optional[Dict[str, Any]], permission: str = "runs:read") -> None:
    if not has_permission(user, permission) or not can_access_run(user, scope):
        raise PermissionError(f"run access required: {permission}")


def has_org_permission(
    user: Optional[Dict[str, Any]],
    org_id: str,
    permission: str,
    team_id: Optional[str] = None,
    project_id: Optional[str] = None,
) -> bool:
    tenant = get_tenant_repository()
    if not user or not tenant.scope_exists(org_id, team_id, project_id):
        return False
    if is_global_admin(user):
        return True
    role = tenant.membership_role(user["user_id"], org_id, team_id=team_id, project_id=project_id)
    return has_role_permission(role, permission)
