"""Append-only security audit events."""
from typing import Any, Dict, Optional

from .repositories import get_audit_repository


def record(action: str, *, actor_id: Optional[str] = None, resource_type: Optional[str] = None,
           resource_id: Optional[str] = None, organization_id: Optional[str] = None,
           metadata: Optional[Dict[str, Any]] = None, ip_address: Optional[str] = None,
           user_agent: Optional[str] = None) -> None:
    """Record an event; audit failures must never break application work."""
    try:
        get_audit_repository().append(actor_id or "anonymous", action, resource_type, resource_id,
                                                     organization_id, metadata or {}, ip_address, user_agent)
    except Exception:
        return
