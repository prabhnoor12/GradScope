from __future__ import annotations
from .telemetry import SQLiteTelemetryRepository

class SQLiteIntegrationRepository:
    """Integration outbox repository; Storage remains only the compatibility backend."""
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage
    def list_integrations(self, organization_id=None, enabled=True): return self.storage.list_integrations(organization_id, enabled)
    def enqueue(self, event_id, event_type, organization_id, incident_id, run_id, payload): return self.storage.enqueue_integration_event(event_id,event_type,organization_id,incident_id,run_id,payload)
    def pending(self, limit=25): return self.storage.list_pending_integration_events(limit)
    def delivered(self, event_id): return self.storage.mark_integration_delivered(event_id)
    def failed(self, event_id, error): return self.storage.mark_integration_failed(event_id,error)
