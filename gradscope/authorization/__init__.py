"""Centralized authorization primitives for GradScope."""

from .permissions import (
    GLOBAL_ADMIN_ROLE,
    ORG_ADMIN_ROLE,
    ROLE_PERMISSIONS,
    has_permission,
)
from .policies import can_access_run, has_org_permission, is_global_admin, require_permission, require_run_access

__all__ = [
    "GLOBAL_ADMIN_ROLE",
    "ORG_ADMIN_ROLE",
    "ROLE_PERMISSIONS",
    "can_access_run",
    "has_org_permission",
    "has_permission",
    "is_global_admin",
    "require_permission",
    "require_run_access",
]
