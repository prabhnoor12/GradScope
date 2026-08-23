"""Permission names and role-to-permission mapping.

Authentication identifies a principal. This module intentionally contains no
HTTP or database code; it only answers whether a principal has a capability.
"""

from typing import Any, Dict, FrozenSet, Optional

GLOBAL_ADMIN_ROLE = "global_admin"
ORG_ADMIN_ROLE = "org_admin"

PERMISSIONS = frozenset(
    {
        "runs:read",
        "runs:create",
        "runs:export",
        "runs:delete",
        "runs:annotate",
        "issues:read",
        "issues:manage",
        "projects:read",
        "projects:manage",
        "memberships:read",
        "memberships:manage",
        "organizations:manage",
        "users:manage",
        "billing:manage",
        "datasets:read",
        "datasets:create",
        "datasets:commit",
        "datasets:manage",
        "datasets:rollback",
    }
)

ROLE_PERMISSIONS: Dict[str, FrozenSet[str]] = {
    # "admin" remains supported for backwards compatibility with existing
    # databases and API responses. New code should use global_admin.
    "admin": PERMISSIONS,
    GLOBAL_ADMIN_ROLE: PERMISSIONS,
    "viewer": frozenset({"runs:read", "issues:read", "projects:read", "datasets:read"}),
    "editor": frozenset(
        {
            "runs:read",
            "runs:create",
            "runs:export",
            "runs:annotate",
            "issues:read",
            "issues:manage",
            "projects:read",
            "datasets:read", "datasets:create", "datasets:commit",
        }
    ),
    ORG_ADMIN_ROLE: frozenset(
        {
            "runs:read",
            "runs:create",
            "runs:export",
            "runs:annotate",
            "issues:read",
            "issues:manage",
            "projects:read",
            "projects:manage",
            "memberships:read",
            "memberships:manage",
            "datasets:read", "datasets:create", "datasets:commit", "datasets:manage", "datasets:rollback",
        }
    ),
}


def has_permission(user: Optional[Dict[str, Any]], permission: str) -> bool:
    """Return whether an authenticated identity has a global permission."""
    if not user or permission not in PERMISSIONS:
        return False
    if user.get("kind") == "service":
        return permission in set(user.get("scopes", []))
    role = user.get("role") or user.get("global_role")
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def has_role_permission(role: Optional[str], permission: str) -> bool:
    """Check a permission for a scoped membership role."""
    if role == "admin":
        role = ORG_ADMIN_ROLE
    return permission in ROLE_PERMISSIONS.get(role or "", frozenset())
