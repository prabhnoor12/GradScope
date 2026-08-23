import hashlib
import uuid

def new_id(prefix="id"):
    return f"{prefix}_{uuid.uuid4().hex[:24]}"

def idempotency_key(*parts):
    return hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()
