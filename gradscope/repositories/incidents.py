from __future__ import annotations

import time
import uuid


INCIDENT_KEYS = ("incident_id", "run_id", "fingerprint", "title", "status", "severity", "first_step", "last_step", "alert_count", "acknowledged_by", "acknowledged_at", "resolved_by", "resolved_at", "resolution", "created_at", "updated_at")


class PostgresIncidentRepository:
    def __init__(self, database):
        self.database = database
        self.database.migrate()

    def _row(self, row):
        return dict(zip(INCIDENT_KEYS, row)) if row else None

    def create_or_update(self, run_id, fingerprint, severity, step=None, title=None, conn=None):
        now = int(time.time())
        owns_transaction = conn is None
        context = self.database.transaction() if owns_transaction else None
        if owns_transaction:
            with context as transaction:
                return self.create_or_update(run_id, fingerprint, severity, step, title, transaction)
        row = conn.execute("SELECT incident_id FROM incidents WHERE run_id=%s AND fingerprint=%s AND status IN ('open','acknowledged','in_progress') FOR UPDATE", (run_id, fingerprint)).fetchone()
        if row:
            conn.execute("UPDATE incidents SET last_step=%s, alert_count=alert_count+1, updated_at=%s, severity=%s WHERE incident_id=%s", (step, now, severity, row[0]))
            return row[0]
        incident_id = "inc_" + uuid.uuid4().hex[:24]
        try:
            conn.execute("INSERT INTO incidents(incident_id,run_id,fingerprint,title,status,severity,first_step,last_step,created_at,updated_at) VALUES (%s,%s,%s,%s,'open',%s,%s,%s,%s,%s)", (incident_id, run_id, fingerprint, title or fingerprint, severity, step, step, now, now))
        except Exception:
            # A concurrent alert may have created the active row. Re-read it
            # under the transaction instead of creating duplicate incidents.
            row = conn.execute("SELECT incident_id FROM incidents WHERE run_id=%s AND fingerprint=%s AND status IN ('open','acknowledged','in_progress') FOR UPDATE", (run_id, fingerprint)).fetchone()
            if not row:
                raise
            conn.execute("UPDATE incidents SET last_step=%s, alert_count=alert_count+1, updated_at=%s, severity=%s WHERE incident_id=%s", (step, now, severity, row[0]))
            return row[0]
        return incident_id

    def list_for_run(self, run_id):
        with self.database.connection() as conn:
            rows = conn.execute("SELECT incident_id,run_id,fingerprint,title,status,severity,first_step,last_step,alert_count,acknowledged_by,acknowledged_at,resolved_by,resolved_at,resolution,created_at,updated_at FROM incidents WHERE run_id=%s ORDER BY updated_at DESC", (run_id,)).fetchall()
        return [self._row(row) for row in rows]

    def update_status(self, incident_id, status, actor_id, resolution=None):
        now = int(time.time())
        with self.database.transaction() as conn:
            if status == "acknowledged":
                cur = conn.execute("UPDATE incidents SET status=%s,acknowledged_by=%s,acknowledged_at=%s,updated_at=%s WHERE incident_id=%s AND status='open'", (status, actor_id, now, now, incident_id))
            elif status in {"resolved", "dismissed"}:
                cur = conn.execute("UPDATE incidents SET status=%s,resolved_by=%s,resolved_at=%s,resolution=%s,updated_at=%s WHERE incident_id=%s AND status IN ('open','acknowledged','in_progress')", (status, actor_id, now, resolution, now, incident_id))
            elif status == "in_progress":
                cur = conn.execute("UPDATE incidents SET status=%s,updated_at=%s WHERE incident_id=%s AND status IN ('open','acknowledged')", (status, now, incident_id))
            else:
                raise ValueError("invalid incident status")
            return cur.rowcount > 0
