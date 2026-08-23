from __future__ import annotations

import json
import time

from ..storage import Storage


class SQLiteTelemetryRepository:
    def __getattr__(self, name):
        return getattr(Storage, name)

    def metric_history(self, run_id, name):
        return [{"step": s, "epoch": e, "value": v} for s, e, v in Storage.fetch_metrics(run_id, name, 100000)][::-1]

    def grad_history(self, run_id, name):
        Storage.flush_pending()
        rows = Storage._conn.execute("SELECT epoch, avg(norm) FROM grad_stats WHERE run_id=? AND name=? GROUP BY epoch ORDER BY epoch ASC", (run_id, name)).fetchall()
        return [{"epoch": e, "norm": n} for e, n in rows]


class PostgresTelemetryRepository:
    def __init__(self, database):
        self.database = database
        self.database.migrate()
        from .postgres import PostgresRunRepository
        self.run_repository = PostgresRunRepository(database)
        from .incidents import PostgresIncidentRepository
        self.incident_repository = PostgresIncidentRepository(database)
        self._listeners = []

    def __getattr__(self, name):
        return getattr(self.run_repository, name)

    def run_exists(self, run_id):
        with self.database.connection() as c: return c.execute("SELECT 1 FROM runs WHERE run_id=%s", (run_id,)).fetchone() is not None

    def get_run_scope(self, run_id):
        with self.database.connection() as c: row=c.execute("SELECT owner_id,org_id,team_id,project_id FROM runs WHERE run_id=%s", (run_id,)).fetchone()
        return {"owner_id":row[0],"org_id":row[1],"team_id":row[2],"project_id":row[3]} if row else None

    def get_run_metadata(self, run_id):
        with self.database.connection() as c: row=c.execute("SELECT framework,config,env,owner_id,org_id,team_id,project_id,status FROM runs WHERE run_id=%s", (run_id,)).fetchone()
        if not row: return None
        return {"run_id":run_id,"framework":row[0],"config":row[1] if isinstance(row[1],dict) else json.loads(row[1] or "{}"),"env":row[2] if isinstance(row[2],dict) else json.loads(row[2] or "{}"),"owner_id":row[3],"org_id":row[4],"team_id":row[5],"project_id":row[6],"status":row[7]}

    def register_listener(self, fn):
        if fn not in self._listeners: self._listeners.append(fn)

    def unregister_listener(self, fn):
        if fn in self._listeners: self._listeners.remove(fn)

    def _notify(self, event, payload):
        for fn in list(self._listeners):
            try: fn(event, payload)
            except Exception: pass

    def _json(self, value):
        return json.dumps(value or {}, separators=(",", ":"))

    def insert_grad_stats_batch(self, rows):
        if not rows: return
        with self.database.transaction() as c:
            c.executemany("INSERT INTO grad_stats(run_id,step,epoch,name,norm,mean,max) VALUES (%s,%s,%s,%s,%s,%s,%s)", rows)

    def insert_weight_updates_batch(self, rows):
        if not rows: return
        with self.database.transaction() as c:
            c.executemany("INSERT INTO weight_updates(run_id,step,epoch,name,update_norm) VALUES (%s,%s,%s,%s,%s)", rows)

    def insert_drift_batch(self, rows):
        if not rows: return
        with self.database.transaction() as c:
            c.executemany("INSERT INTO drift(run_id,epoch,name,drift_norm) VALUES (%s,%s,%s,%s)", rows)

    def insert_metric(self, run_id, step, epoch, name, value):
        with self.database.transaction() as c:
            c.execute("INSERT INTO metrics(run_id,step,epoch,name,value) VALUES (%s,%s,%s,%s,%s)", (run_id,step,epoch,name,value))
        self._notify("metric", {"run_id":run_id,"step":step,"epoch":epoch,"name":name,"value":value})

    def record_event(self, run_id, event_type, step=None, epoch=None, severity="info", message=None, payload=None):
        with self.database.transaction() as c:
            c.execute("INSERT INTO run_events(run_id,ts_ns,step,epoch,event_type,severity,message,payload) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)", (run_id,time.time_ns(),step,epoch,event_type,severity,message,self._json(payload)))

    def insert_alert(self, run_id, step, epoch, type_, message, severity, evidence=None, confidence=None, dedupe_key=None):
        with self.database.transaction() as c:
            c.execute("INSERT INTO alerts(run_id,step,epoch,type,message,severity,evidence,confidence,dedupe_key) VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s,%s)", (run_id,step,epoch,type_,message,severity,self._json(evidence),confidence,dedupe_key))
            if severity.lower() in {"critical", "high"}:
                self.incident_repository.create_or_update(run_id, type_, severity.lower(), step, message, c)
        self._notify("alert", {"run_id":run_id,"step":step,"epoch":epoch,"type":type_,"message":message,"severity":severity,"evidence":evidence or {},"confidence":confidence,"dedupe_key":dedupe_key})

    def fetch_metrics(self, run_id, name, limit=100):
            with self.database.connection() as c: return c.execute("SELECT step,epoch,value FROM metrics WHERE run_id=%s AND name=%s ORDER BY step DESC LIMIT %s", (run_id,name,max(1,min(limit,10000)))).fetchall()

    def metric_history(self, run_id, name):
        return [{"step": r[0], "epoch": r[1], "value": r[2]} for r in self.fetch_metrics(run_id, name, 100000)][::-1]

    def grad_history(self, run_id, name):
        with self.database.connection() as c:
            rows = c.execute("SELECT epoch,avg(norm) FROM grad_stats WHERE run_id=%s AND name=%s GROUP BY epoch ORDER BY epoch ASC", (run_id,name)).fetchall()
        return [{"epoch": r[0], "norm": r[1]} for r in rows]

    def fetch_grad_stats(self, run_id, epoch):
        with self.database.connection() as c: return c.execute("SELECT name,norm,mean,max FROM grad_stats WHERE run_id=%s AND epoch=%s", (run_id,epoch)).fetchall()

    def fetch_events(self, run_id, limit=500):
        with self.database.connection() as c: rows=c.execute("SELECT id,ts_ns,step,epoch,event_type,severity,message,payload FROM run_events WHERE run_id=%s ORDER BY id ASC LIMIT %s", (run_id,max(1,min(limit,10000)))).fetchall()
        return [{"id":r[0],"ts_ns":r[1],"step":r[2],"epoch":r[3],"event_type":r[4],"severity":r[5],"message":r[6],"payload":r[7] if isinstance(r[7],dict) else json.loads(r[7] or "{}")} for r in rows]

    def fetch_alerts(self, run_id):
        with self.database.connection() as c: rows=c.execute("SELECT step,epoch,type,message,severity,evidence,confidence,dedupe_key FROM alerts WHERE run_id=%s ORDER BY step ASC", (run_id,)).fetchall()
        return [{"step":r[0],"epoch":r[1],"type":r[2],"message":r[3],"severity":r[4],"evidence":r[5] if isinstance(r[5],dict) else json.loads(r[5] or "{}"),"confidence":r[6],"dedupe_key":r[7]} for r in rows]
