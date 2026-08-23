from __future__ import annotations
import json, urllib.request

def payload_text(event):
    return {"text": f"GradScope: {event['event_type']} — incident {event.get('incident_id') or 'n/a'} — {event.get('url') or ''}"}

def send_webhook(url, event, timeout=8):
    request=urllib.request.Request(url, data=json.dumps(payload_text(event)).encode(), headers={"Content-Type":"application/json","User-Agent":"GradScope-Integration/1"}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status < 200 or response.status >= 300: raise RuntimeError(f"webhook returned HTTP {response.status}")

def send_slack(url, event): send_webhook(url,event)
def send_teams(url, event): send_webhook(url,event)
def send_pagerduty(url, event): send_webhook(url,event)
def send_jira(url, event): send_webhook(url,event)
