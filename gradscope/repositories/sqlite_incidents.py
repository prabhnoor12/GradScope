from __future__ import annotations

class SQLiteIncidentRepository:
    """Incident and SLA repository boundary used by workers and APIs."""
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage
    def active(self): return self.storage.list_all_active_incidents()
    def ensure_sla(self, incident_id, severity, created_at): return self.storage.ensure_incident_sla(incident_id,severity,created_at)
    def sla(self, incident_id): return self.storage.incident_sla(incident_id)
    def escalate(self, incident_id): return self.storage.escalate_incident(incident_id)
    def comments(self, incident_id): return self.storage.list_incident_comments(incident_id)
    def add_comment(self, incident_id, actor_id, body): return self.storage.add_incident_comment(incident_id,actor_id,body)
    def history(self, incident_id): return self.storage.list_incident_history(incident_id)
    def assign(self, incident_id, owner_id, watcher_id, actor_id): return self.storage.set_incident_assignment(incident_id,owner_id,watcher_id,actor_id)
    def review(self, incident_id): return self.storage.get_incident_review(incident_id)
    def save_review(self, *args): return self.storage.save_incident_review(*args)
