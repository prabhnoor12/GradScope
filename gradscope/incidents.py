"""Unified, evidence-preserving incident timelines."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .storage import Storage


_SEVERITY_ORDER = {"critical": 0, "high": 1, "warning": 2, "error": 2, "info": 3}


def incident_timeline(run_id: str, limit: int = 500, focus_step: Optional[int] = None,
                      context_steps: int = 50) -> List[Dict[str, Any]]:
    """Merge timeline events and alerts into one deterministic incident stream."""
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_telemetry_repository
        telemetry = get_telemetry_repository()
        if not telemetry.run_exists(run_id): raise ValueError("run not found")
        events = telemetry.fetch_events(run_id, limit=max(1, min(limit * 3, 10000)))
        alerts = telemetry.fetch_alerts(run_id)
    else:
        if not Storage.run_exists(run_id): raise ValueError("run not found")
        events = Storage.fetch_events(run_id, limit=max(1, min(limit * 3, 10000)))
        alerts = Storage.fetch_alerts(run_id)
    if focus_step is not None:
        context_steps = max(0, min(context_steps, 10000))
        low, high = focus_step - context_steps, focus_step + context_steps
        events = [event for event in events if event.get("step") is None or low <= event.get("step") <= high]
        alerts = [alert for alert in alerts if alert.get("step") is None or low <= alert.get("step") <= high]
    alert_keys = {(alert.get("step"), alert.get("type")) for alert in alerts}
    merged: List[Dict[str, Any]] = []
    for event in events:
        # The monitor emits an alert row and an alert_raised event. Keep the
        # durable alert as the canonical incident record instead of showing a
        # confusing duplicate in the investigation stream.
        payload = event.get("payload") or {}
        alert_type = payload.get("type") if isinstance(payload, dict) else None
        if event.get("event_type") == "alert_raised" and (event.get("step"), alert_type) in alert_keys:
            continue
        merged.append({
            "event_id": f"event:{event.get('id')}",
            "source": "timeline",
            "event_type": event.get("event_type"),
            "severity": event.get("severity", "info"),
            "step": event.get("step"),
            "epoch": event.get("epoch"),
            "ts_ns": event.get("ts_ns"),
            "message": event.get("message"),
            "evidence": payload,
            "incident_id": None,
        })
    for index, alert in enumerate(alerts):
        merged.append({
            "event_id": f"alert:{index}",
            "source": "alert",
            "event_type": alert.get("type"),
            "severity": alert.get("severity", "warning"),
            "step": alert.get("step"),
            "epoch": alert.get("epoch"),
            "ts_ns": None,
            "message": alert.get("message"),
            "evidence": alert.get("evidence") or {},
            "confidence": alert.get("confidence"),
            "dedupe_key": alert.get("dedupe_key"),
            "incident_id": f"incident:{alert.get('type')}:{alert.get('step')}",
        })
    merged.sort(key=lambda item: (
        item.get("step") is None,
        item.get("step") if item.get("step") is not None else 0,
        _SEVERITY_ORDER.get(item.get("severity"), 4),
        item.get("ts_ns") or 0,
        item["event_id"],
    ))
    # Associate nearby context with the closest preceding alert. This makes
    # the UI able to render one incident card with its surrounding evidence.
    active_incident = None
    for item in merged:
        if item["source"] == "alert":
            active_incident = item["incident_id"]
        elif active_incident and item.get("step") is not None:
            item["incident_id"] = active_incident
    return merged[-max(1, min(limit, 5000)):]
