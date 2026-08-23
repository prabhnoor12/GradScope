"""Small, dependency-free user and API-key authentication layer."""
import hashlib
import hmac
import os
import secrets
import time
import re
import threading
import json
import ipaddress
from typing import Any, Dict, Optional

from .storage import Storage
from .repositories import get_identity_repository
from .authorization.policies import can_access_run as policy_can_access_run, is_global_admin


_bootstrap_lock = threading.Lock()
_bootstrapped_admin_marker: Optional[tuple[str, str]] = None


def _hash_secret(secret: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    rounds = 240_000
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode(), salt, rounds)
    return f"pbkdf2_sha256${rounds}${salt.hex()}${digest.hex()}"


def _verify_secret(secret: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        rounds = int(rounds)
        if rounds < 100_000 or rounds > 1_000_000:
            return False
        digest = hashlib.pbkdf2_hmac("sha256", secret.encode(), bytes.fromhex(salt), rounds)
        return hmac.compare_digest(digest.hex(), expected)
    except (TypeError, ValueError, OverflowError):
        return False


def is_legacy_admin_key(api_key: Optional[str]) -> bool:
    configured = os.environ.get("GRADSCOPE_API_KEY")
    return bool(configured and api_key and hmac.compare_digest(api_key, configured))


def _bootstrap_admin() -> None:
    global _bootstrapped_admin_marker
    key = os.environ.get("GRADSCOPE_ADMIN_API_KEY")
    if not key:
        return
    with _bootstrap_lock:
        identity = get_identity_repository()
        marker = (os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite"), os.environ.get("GRADSCOPE_DB", ""), key)
        if _bootstrapped_admin_marker == marker:
            return
        identity.ensure_user("admin", "admin", _hash_secret(key), role="admin")
        _bootstrapped_admin_marker = marker


def _ip_allowed(client_ip, allowed_ips):
    if not allowed_ips: return True
    try: return any(ipaddress.ip_address(client_ip) in ipaddress.ip_network(value, strict=False) for value in json.loads(allowed_ips or "[]"))
    except (ValueError, TypeError, json.JSONDecodeError): return False


def authenticate(api_key: Optional[str], client_ip: Optional[str] = None) -> Optional[Dict[str, Any]]:
    if not api_key:
        return None
    _bootstrap_admin()
    identity = get_identity_repository()
    if "." in api_key:
        key_id, secret = api_key.split(".", 1)
        if key_id.startswith("gs_"):
            row = identity.find_api_key(key_id)
            if row:
                _, owner_id, name, key_type, key_hash, scopes, org_id, expires_at, revoked_at, allowed_ips, owner_username, owner_role = row
                if expires_at is not None and expires_at <= int(time.time()):
                    if key_type == "service":
                        from .audit import record
                        record("service_account.expired", resource_type="service_account", resource_id=key_id, organization_id=org_id, metadata={"expires_at": expires_at})
                    return None
                if revoked_at is None and _ip_allowed(client_ip, allowed_ips) and _verify_secret(secret, key_hash):
                    identity.touch_api_key(key_id)
                    return {"user_id": owner_id, "username": owner_username or name, "role": "service" if key_type == "service" else (owner_role or "viewer"), "kind": key_type, "scopes": json.loads(scopes or "[]"), "org_id": org_id, "key_id": key_id}
            return None
    row = identity.find_user_keys()
    for user_id, username, role, key_hash in row:
        if _verify_secret(api_key, key_hash):
            return {"user_id": user_id, "username": username, "role": role}
    now = int(time.time())
    for service_id, name, key_hash, scopes, org_id, expires_at, _revoked_at in identity.find_service_keys():
        if expires_at is not None and expires_at <= now:
            from .audit import record
            record("service_account.expired", resource_type="service_account", resource_id=service_id, organization_id=org_id, metadata={"expires_at": expires_at})
            continue
        if _verify_secret(api_key, key_hash):
            return {"user_id": service_id, "username": name, "role": "service", "kind": "service", "scopes": json.loads(scopes or "[]"), "org_id": org_id}
    return None


def authenticate_session(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    from .enterprise_identity import verify_session
    identity = verify_session(token)
    if identity:
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_security_repository
            if not get_security_repository().get_session(identity["session_id"], token): return None
        else:
            from .repositories import get_security_domain_repository
            row = next((s for s in get_security_domain_repository().list_sessions(identity["user_id"]) if s["session_id"] == identity.get("session_id")), None)
            if not row or row["revoked_at"] or row["expires_at"] <= int(time.time()): return None
    return identity


def create_user(username: str, role: str = "viewer") -> Dict[str, str]:
    username = username.strip()
    if role not in {"global_admin", "admin", "editor", "viewer"}:
        raise ValueError("role must be global_admin, editor, or viewer")
    if not username or len(username) > 128 or not re.fullmatch(r"[A-Za-z0-9_.@+-]+", username):
        raise ValueError("username must contain 1-128 safe characters")
    if username.lower() == "admin":
        raise ValueError("admin is reserved")
    user_id = secrets.token_urlsafe(12)
    key_id = "gs_key_" + secrets.token_urlsafe(10)
    secret = secrets.token_urlsafe(30)
    api_key = key_id + "." + secret
    identity = get_identity_repository()
    identity.insert_user(user_id, username, _hash_secret(api_key), role=role)
    from .authorization.permissions import ROLE_PERMISSIONS
    identity.insert_api_key(key_id, user_id, "default", "user", _hash_secret(secret), json.dumps(sorted(ROLE_PERMISSIONS.get(role, []))))
    return {"user_id": user_id, "username": username, "role": role, "api_key": api_key}


def rotate_api_key(user_id: str) -> Optional[str]:
    key_id = "gs_key_" + secrets.token_urlsafe(10)
    secret = secrets.token_urlsafe(30)
    api_key = key_id + "." + secret
    identity = get_identity_repository()
    identity.revoke_owner_api_keys(user_id)
    if not identity.update_user_key(user_id, _hash_secret(api_key)):
        return None
    identity.insert_api_key(key_id, user_id, "default", "user", _hash_secret(secret), json.dumps(["runs:read", "runs:create", "runs:export"]))
    return api_key


def create_service_account(name: str, scopes: list[str], org_id: Optional[str] = None, expires_at: Optional[int] = None) -> Dict[str, Any]:
    from .authorization.permissions import PERMISSIONS
    name = name.strip()
    if not name or len(name) > 128:
        raise ValueError("service account name must be 1-128 characters")
    invalid = sorted(set(scopes) - set(PERMISSIONS))
    if invalid:
        raise ValueError(f"unknown service account scopes: {', '.join(invalid)}")
    service_id = "gs_svc_" + secrets.token_urlsafe(12)
    secret = secrets.token_urlsafe(30)
    api_key = service_id + "." + secret
    identity = get_identity_repository()
    identity.insert_service_account(service_id, name, _hash_secret(api_key), json.dumps(sorted(set(scopes))), org_id, expires_at)
    identity.insert_api_key(service_id, service_id, name, "service", _hash_secret(secret), json.dumps(sorted(set(scopes))), org_id, expires_at)
    return {"service_id": service_id, "name": name, "scopes": sorted(set(scopes)), "org_id": org_id, "expires_at": expires_at, "api_key": api_key}


def can_access(user: Optional[Dict[str, Any]], owner_id: Optional[str]) -> bool:
    if user is None:
        return False
    return is_global_admin(user) or user.get("user_id") == (owner_id or "local")


def can_access_run(user: Optional[Dict[str, Any]], scope: Optional[Dict[str, Any]]) -> bool:
    return policy_can_access_run(user, scope)
