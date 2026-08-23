"""Stable failure fingerprints and issue-group helpers."""

import hashlib
import json
from typing import Any, Dict


def failure_fingerprint(run_id: str, alert: Dict[str, Any], run: Dict[str, Any]) -> Dict[str, Any]:
    evidence = alert.get("evidence") or {}
    config = run.get("config") or {}
    env = run.get("env") or {}
    context = evidence.get("context") or {}
    failure_context = evidence.get("failure_context")
    if not isinstance(failure_context, dict):
        failure_context = {}
    exception = evidence.get("exception")
    if not isinstance(exception, dict):
        exception = failure_context.get("exception", {})
    if not isinstance(exception, dict):
        exception = {}
    normalized = {
        "exception_type": (evidence.get("exception_type") or exception.get("type") or "").strip(),
        "alert_type": alert.get("type") or "",
        "model": config.get("model") or config.get("model_type") or config.get("model_name") or "",
        "project_id": run.get("project_id"),
        "org_id": run.get("org_id"),
        "team_id": run.get("team_id"),
        "git": env.get("git") or "",
        "layer": evidence.get("layer") or evidence.get("name") or "",
        "dataset_version": context.get("dataset_version") or config.get("dataset_version") or "",
    }
    blob = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    fingerprint = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    title = alert.get("message") or alert.get("type") or "training failure"
    return {"fingerprint": fingerprint, "title": title[:500], "dimensions": normalized}
