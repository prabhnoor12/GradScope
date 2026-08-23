from __future__ import annotations
import time, uuid, json
from .providers import send_webhook, send_slack, send_teams, send_pagerduty, send_jira

SENDERS={"webhook":send_webhook,"slack":send_slack,"teams":send_teams,"pagerduty":send_pagerduty,"jira":send_jira}

def enqueue_event(event_type, organization_id, payload, incident_id=None, run_id=None):
    from ..repositories import get_integration_repository
    repo=get_integration_repository()
    return Storage.enqueue_integration_event("evt_"+uuid.uuid4().hex[:24],event_type,organization_id,incident_id,run_id,payload)

def deliver_pending(limit=25):
    from ..storage import Storage
    delivered=0
    for item in repo.pending(limit):
        try:
            item["payload"] = json.loads(item["payload"] or "{}")
            for target in repo.list_integrations(item["organization_id"], enabled=True):
                sender=SENDERS.get(target["provider"])
                if sender: sender(target["endpoint"],item["payload"])
            repo.delivered(item["event_id"]); delivered+=1
        except Exception as exc:
            repo.failed(item["event_id"],str(exc))
    return delivered
