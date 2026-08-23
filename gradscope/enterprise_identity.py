"""Enterprise identity configuration and SCIM helpers.

OIDC and SAML assertion validation deliberately belong to optional provider
adapters; this module only handles validated claims, role mapping, and SCIM.
It never trusts a client-supplied role without an authenticated provider.
"""
from __future__ import annotations

import os
import re
import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any, Dict, Optional


SUPPORTED_PROVIDERS = {"oidc", "saml", "entra", "okta", "google"}
ROLE_ORDER = {"viewer": 0, "editor": 1, "org_admin": 2, "global_admin": 3}


def provider_config() -> Dict[str, Any]:
    provider = os.environ.get("GRADSCOPE_IDP_PROVIDER", "").strip().lower()
    if provider and provider not in SUPPORTED_PROVIDERS:
        raise ValueError("GRADSCOPE_IDP_PROVIDER must be oidc, saml, entra, okta, or google")
    return {
        "enabled": bool(provider), "provider": provider or None,
        "oidc_issuer": os.environ.get("GRADSCOPE_OIDC_ISSUER"),
        "oidc_client_id": os.environ.get("GRADSCOPE_OIDC_CLIENT_ID"),
        "saml_metadata_url": os.environ.get("GRADSCOPE_SAML_METADATA_URL"),
        "scim_enabled": os.environ.get("GRADSCOPE_SCIM_ENABLED", "false").lower() in {"1", "true", "yes"},
    }


def map_groups_to_role(groups: list[str], default: str = "viewer") -> str:
    mapping = {}
    for item in os.environ.get("GRADSCOPE_IDP_GROUP_ROLE_MAP", "").split(","):
        if "=" in item:
            group, role = item.split("=", 1)
            if role.strip() in ROLE_ORDER:
                mapping[group.strip()] = role.strip()
    candidates = [mapping[g] for g in groups if g in mapping]
    return max(candidates, key=lambda role: ROLE_ORDER[role], default=default)


def claims_to_identity(claims: Dict[str, Any]) -> Dict[str, Any]:
    subject = str(claims.get("sub") or "").strip()
    username = str(claims.get("email") or claims.get("preferred_username") or "").strip().lower()
    groups = claims.get("groups") or claims.get("roles") or []
    if isinstance(groups, str): groups = [groups]
    if not subject or not username or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", username):
        raise ValueError("validated identity must contain sub and a valid email")
    return {"external_id": subject, "username": username, "groups": list(groups), "role": map_groups_to_role(list(groups))}


def scim_user(user_id: str, username: str, role: str, active: bool = True) -> Dict[str, Any]:
    return {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "id": user_id, "userName": username, "active": active, "roles": [{"value": role}], "meta": {"resourceType": "User"}}


def _session_secret() -> bytes:
    value = os.environ.get("GRADSCOPE_SESSION_SECRET")
    if not value or len(value) < 32:
        raise RuntimeError("GRADSCOPE_SESSION_SECRET must contain at least 32 characters")
    return value.encode()


def issue_session(identity: Dict[str, Any]) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"session_id": identity.get("session_id") or "ses_" + uuid.uuid4().hex[:20], "user_id": identity["user_id"], "username": identity["username"], "role": identity["role"], "exp": int(time.time()) + 28800}, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(_session_secret(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def verify_session(token: Optional[str]) -> Optional[Dict[str, Any]]:
    try:
        payload, signature = token.split(".", 1)
        expected = hmac.new(_session_secret(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected): return None
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(data.get("exp", 0)) <= int(time.time()): return None
        return {"session_id": data["session_id"], "user_id": data["user_id"], "username": data["username"], "role": data["role"], "kind": "session"}
    except (ValueError, TypeError, KeyError, RuntimeError, json.JSONDecodeError):
        return None

def persist_session(session_id, token, user_id, ip_address, user_agent, expires_at):
    if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_security_repository
        return get_security_repository().create_session(session_id, token, user_id, ip_address, user_agent, expires_at)
    from .storage import Storage
    return Storage.create_session(session_id, __import__("hashlib").sha256(token.encode()).hexdigest(), user_id, ip_address, user_agent, expires_at)


def saml_client_config() -> Dict[str, Any]:
    required = {"strict": True, "debug": False, "sp": {"entityId": os.environ.get("GRADSCOPE_SAML_SP_ENTITY_ID", ""), "assertionConsumerService": {"url": os.environ.get("GRADSCOPE_SAML_ACS_URL", ""), "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"}}, "idp": {"entityId": os.environ.get("GRADSCOPE_SAML_IDP_ENTITY_ID", ""), "singleSignOnService": {"url": os.environ.get("GRADSCOPE_SAML_SSO_URL", "")}, "x509cert": os.environ.get("GRADSCOPE_SAML_IDP_X509_CERT", "")}}
    if not all((required["sp"]["entityId"], required["sp"]["assertionConsumerService"]["url"], required["idp"]["entityId"], required["idp"]["singleSignOnService"]["url"], required["idp"]["x509cert"])):
        raise RuntimeError("SAML SP and IdP settings are incomplete")
    return required


def saml_request(request, form: Optional[Dict[str, Any]] = None):
    try:
        from onelogin.saml2.auth import OneLogin_Saml2_Auth
    except ImportError as exc:
        raise RuntimeError("Install gradscope[enterprise-auth] for SAML support") from exc
    url = str(request.url)
    parsed = request.url
    data = {"https": "on" if request.url.scheme == "https" else "off", "http_host": request.url.netloc, "server_port": str(request.url.port or (443 if request.url.scheme == "https" else 80)), "script_name": "", "get_data": dict(request.query_params), "post_data": form or {}}
    return OneLogin_Saml2_Auth(data, saml_client_config())
