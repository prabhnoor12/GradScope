"""Small, supervised worker entry point.

Run this under systemd, Kubernetes, or a process supervisor. Work is bounded
per cycle so shutdown remains prompt and failed providers cannot block forever.
"""
from __future__ import annotations
import time

def run_once(outbox_limit=25):
    from ..integrations import deliver_pending
    delivered=deliver_pending(outbox_limit)
    escalated=run_sla_once()
    profiled=run_dataset_once()
    return {"delivered":delivered,"escalated":escalated,"datasets_profiled":profiled}

def run_dataset_once(limit=25):
    from ..repositories import get_dataset_repository
    try: return get_dataset_repository().process_pending(limit)
    except Exception: return 0

def run_sla_once():
    import os
    if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from ..repositories import get_incident_workflow_repository
        repo=get_incident_workflow_repository(); escalated=0
        for incident in repo.active_incidents():
            repo.ensure_sla(incident["incident_id"],incident["severity"],incident["created_at"])
            sla=repo.sla(incident["incident_id"])
            if sla and (sla["acknowledgement_breached"] or sla["resolution_breached"]) and repo.escalate(incident["incident_id"]): escalated+=1
        return escalated
    from ..repositories import get_incident_repository
    repo=get_incident_repository()
    escalated=0
    for incident in repo.active():
        repo.ensure_sla(incident["incident_id"],incident["severity"],incident["created_at"])
        sla=repo.sla(incident["incident_id"])
        if sla and (sla["acknowledgement_breached"] or sla["resolution_breached"]) and repo.escalate(incident["incident_id"]):
            escalated+=1
    return escalated

def serve(interval=15):
    while True:
        run_once()
        time.sleep(max(1, interval))
