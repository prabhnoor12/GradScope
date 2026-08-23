"""Durable event-ingestion repositories for the SDK and hosted API."""
from __future__ import annotations

import hashlib
import json
import secrets
import time
import uuid
from typing import Any, Dict, Optional


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_project_key() -> tuple[str, str]:
    identifier = "proj_" + secrets.token_urlsafe(12)
    secret = secrets.token_urlsafe(32)
    return identifier, identifier + "." + secret


class EventRepository:
    def create_project_key(self, organization_id: str, project_id: str, name: str = "default") -> Dict[str, Any]:
        raise NotImplementedError

    def ingest(self, event: Dict[str, Any], project_key: str) -> Dict[str, Any]:
        raise NotImplementedError

    def list_events(self, user_id: Optional[str], organization_id: str, project_id: Optional[str] = None, limit: int = 100):
        raise NotImplementedError

    def create_release(self, data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def create_deployment(self, data: Dict[str, Any]) -> Dict[str, Any]: raise NotImplementedError
    def list_releases(self, organization_id: str, project_id: str, limit: int = 100): raise NotImplementedError
    def list_trace(self, organization_id: str, project_id: str, trace_id: str): raise NotImplementedError
    def revoke_project_key(self, project_key_id: str, organization_id: str) -> bool: raise NotImplementedError


class SQLiteEventRepository(EventRepository):
    def __init__(self):
        from ..storage import Storage
        Storage.init()
        self.storage = Storage
        self._ensure_schema()

    def _ensure_schema(self):
        self.storage._conn.execute("""
            CREATE TABLE IF NOT EXISTS event_projects (
                project_key_id TEXT PRIMARY KEY,
                organization_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                name TEXT NOT NULL,
                secret_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                revoked_at INTEGER
            )
        """)
        self.storage._conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                project_key_id TEXT NOT NULL,
                organization_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                timestamp REAL NOT NULL,
                event_type TEXT NOT NULL,
                environment TEXT,
                release TEXT,
                fingerprint TEXT,
                trace_id TEXT,
                span_id TEXT,
                run_id TEXT,
                dataset_version TEXT,
                payload TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)
        self.storage._conn.execute("CREATE INDEX IF NOT EXISTS idx_events_scope_time ON events(organization_id, project_id, timestamp DESC)")
        self.storage._conn.execute("CREATE INDEX IF NOT EXISTS idx_events_fingerprint ON events(project_id, fingerprint, timestamp DESC)")
        self.storage._conn.commit()

    def create_project_key(self, organization_id: str, project_id: str, name: str = "default") -> Dict[str, Any]:
        key_id, raw = new_project_key()
        now = int(time.time())
        if not self.storage._conn.execute("SELECT 1 FROM projects WHERE project_id=? AND org_id=?", (project_id, organization_id)).fetchone():
            raise ValueError("project does not belong to organization")
        self.storage._conn.execute(
            "INSERT INTO event_projects(project_key_id,organization_id,project_id,name,secret_hash,created_at) VALUES(?,?,?,?,?,?)",
            (key_id, organization_id, project_id, name.strip()[:120] or "default", _digest(raw.split(".", 1)[1]), now),
        )
        self.storage._conn.commit()
        return {"project_key_id": key_id, "dsn": raw, "organization_id": organization_id, "project_id": project_id, "created_at": now}

    def _key(self, raw: str):
        if not raw or "." not in raw:
            return None
        key_id, secret = raw.split(".", 1)
        return self.storage._conn.execute(
            "SELECT project_key_id,organization_id,project_id FROM event_projects WHERE project_key_id=? AND secret_hash=? AND revoked_at IS NULL",
            (key_id, _digest(secret)),
        ).fetchone()

    def ingest(self, event: Dict[str, Any], project_key: str) -> Dict[str, Any]:
        key = self._key(project_key)
        if not key:
            raise PermissionError("invalid project key")
        event_id = str(event.get("event_id") or "evt_" + uuid.uuid4().hex)
        payload = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
        existing = self.storage._conn.execute("SELECT event_id FROM events WHERE event_id=?", (event_id,)).fetchone()
        if existing:
            return {"event_id": event_id, "accepted": True, "duplicate": True}
        now = int(time.time())
        self.storage._conn.execute(
            "INSERT INTO events(event_id,project_key_id,organization_id,project_id,timestamp,event_type,environment,release,fingerprint,trace_id,span_id,run_id,dataset_version,payload,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (event_id, key[0], key[1], key[2], float(event.get("timestamp") or time.time()), str(event.get("event_type") or "message"), event.get("environment"), event.get("release"), event.get("fingerprint"), event.get("trace_id"), event.get("span_id"), event.get("run_id") or (event.get("contexts") or {}).get("run", {}).get("run_id"), event.get("dataset_version") or (event.get("contexts") or {}).get("dataset", {}).get("version"), payload, now),
        )
        self.storage._conn.commit()
        return {"event_id": event_id, "accepted": True, "duplicate": False}

    def revoke_project_key(self, project_key_id, organization_id):
        cur = self.storage._conn.execute("UPDATE event_projects SET revoked_at=? WHERE project_key_id=? AND organization_id=? AND revoked_at IS NULL", (int(time.time()), project_key_id, organization_id)); self.storage._conn.commit(); return cur.rowcount == 1

    def list_events(self, user_id, organization_id, project_id=None, limit=100):
        from ..authorization.policies import can_access_run
        query = "SELECT event_id,project_id,timestamp,event_type,environment,release,fingerprint,trace_id,span_id,run_id,dataset_version,payload FROM events WHERE organization_id=?"
        params = [organization_id]
        if project_id:
            query += " AND project_id=?"; params.append(project_id)
        query += " ORDER BY timestamp DESC LIMIT ?"; params.append(max(1, min(int(limit), 1000)))
        rows = self.storage._conn.execute(query, params).fetchall()
        return [{"event_id": r[0], "project_id": r[1], "timestamp": r[2], "event_type": r[3], "environment": r[4], "release": r[5], "fingerprint": r[6], "trace_id": r[7], "span_id": r[8], "run_id": r[9], "dataset_version": r[10], "payload": json.loads(r[11])} for r in rows]

    def create_release(self, data):
        release_id = data.get("release_id") or "rel_" + uuid.uuid4().hex; now = int(time.time())
        self.storage._conn.execute("CREATE TABLE IF NOT EXISTS releases (release_id TEXT PRIMARY KEY,organization_id TEXT NOT NULL,project_id TEXT NOT NULL,name TEXT NOT NULL,commit_sha TEXT,repository TEXT,branch TEXT,dataset_version TEXT,environment TEXT,created_at INTEGER NOT NULL,first_seen INTEGER,last_seen INTEGER)")
        self.storage._conn.execute("INSERT INTO releases(release_id,organization_id,project_id,name,commit_sha,repository,branch,dataset_version,environment,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)", (release_id,data["organization_id"],data["project_id"],data.get("name") or release_id,data.get("commit_sha"),data.get("repository"),data.get("branch"),data.get("dataset_version"),data.get("environment"),now)); self.storage._conn.commit()
        return {**data, "release_id": release_id, "created_at": now}

    def create_deployment(self, data):
        deployment_id = data.get("deployment_id") or "dep_" + uuid.uuid4().hex; now = int(time.time())
        self.storage._conn.execute("CREATE TABLE IF NOT EXISTS deployments (deployment_id TEXT PRIMARY KEY,release_id TEXT NOT NULL,organization_id TEXT NOT NULL,project_id TEXT NOT NULL,environment TEXT NOT NULL,status TEXT NOT NULL,deployed_by TEXT,started_at INTEGER NOT NULL,completed_at INTEGER,metadata TEXT NOT NULL)")
        self.storage._conn.execute("INSERT INTO deployments(deployment_id,release_id,organization_id,project_id,environment,status,deployed_by,started_at,metadata) VALUES(?,?,?,?,?,?,?,?,?)", (deployment_id,data["release_id"],data["organization_id"],data["project_id"],data["environment"],data.get("status") or "started",data.get("deployed_by"),now,json.dumps(data.get("metadata") or {}))); self.storage._conn.commit()
        return {**data, "deployment_id": deployment_id, "started_at": now}

    def list_releases(self, organization_id, project_id, limit=100):
        rows=self.storage._conn.execute("SELECT release_id,name,commit_sha,repository,branch,dataset_version,environment,created_at,first_seen,last_seen FROM releases WHERE organization_id=? AND project_id=? ORDER BY created_at DESC LIMIT ?",(organization_id,project_id,max(1,min(int(limit),1000)))).fetchall()
        keys=("release_id","name","commit_sha","repository","branch","dataset_version","environment","created_at","first_seen","last_seen")
        return [dict(zip(keys,row)) for row in rows]

    def list_trace(self, organization_id, project_id, trace_id):
        trace=self.storage._conn.execute("SELECT trace_id,run_id,environment,release,sampled,start_time,end_time FROM traces WHERE trace_id=? AND organization_id=? AND project_id=?",(trace_id,organization_id,project_id)).fetchone()
        spans=self.storage._conn.execute("SELECT span_id,parent_span_id,name,kind,status,start_time,end_time,attributes FROM spans WHERE trace_id=? AND organization_id=? AND project_id=? ORDER BY start_time",(trace_id,organization_id,project_id)).fetchall()
        return {"trace": dict(zip(("trace_id","run_id","environment","release","sampled","start_time","end_time"),trace)) if trace else None, "spans":[dict(zip(("span_id","parent_span_id","name","kind","status","start_time","end_time","attributes"),s)) for s in spans]}


class PostgresEventRepository(EventRepository):
    def __init__(self, database):
        self.database = database
        self.database.migrate()

    def create_project_key(self, organization_id, project_id, name="default"):
        key_id, raw = new_project_key(); now = int(time.time())
        with self.database.transaction() as c:
            if not c.execute("SELECT 1 FROM projects WHERE project_id=%s AND org_id=%s", (project_id, organization_id)).fetchone(): raise ValueError("project does not belong to organization")
            c.execute("INSERT INTO event_projects(project_key_id,organization_id,project_id,name,secret_hash,created_at) VALUES(%s,%s,%s,%s,%s,%s)", (key_id, organization_id, project_id, name.strip()[:120] or "default", _digest(raw.split(".", 1)[1]), now))
        return {"project_key_id": key_id, "dsn": raw, "organization_id": organization_id, "project_id": project_id, "created_at": now}

    def ingest(self, event, project_key):
        if not project_key or "." not in project_key: raise PermissionError("invalid project key")
        key_id, secret = project_key.split(".", 1)
        with self.database.transaction() as c:
            key = c.execute("SELECT project_key_id,organization_id,project_id FROM event_projects WHERE project_key_id=%s AND secret_hash=%s AND revoked_at IS NULL", (key_id, _digest(secret))).fetchone()
            if not key: raise PermissionError("invalid project key")
            event_id = str(event.get("event_id") or "evt_" + uuid.uuid4().hex)
            payload = json.dumps(event, separators=(",", ":"), ensure_ascii=False)
            c.execute("INSERT INTO events(event_id,project_key_id,organization_id,project_id,timestamp,event_type,environment,release,fingerprint,trace_id,span_id,run_id,dataset_version,payload,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s) ON CONFLICT(event_id) DO NOTHING", (event_id, key[0], key[1], key[2], float(event.get("timestamp") or time.time()), str(event.get("event_type") or "message"), event.get("environment"), event.get("release"), event.get("fingerprint"), event.get("trace_id"), event.get("span_id"), event.get("run_id") or (event.get("contexts") or {}).get("run", {}).get("run_id"), event.get("dataset_version") or (event.get("contexts") or {}).get("dataset", {}).get("version"), payload, int(time.time())))
            inserted = c.rowcount == 1
        return {"event_id": event_id, "accepted": True, "duplicate": not inserted}

    def revoke_project_key(self, project_key_id, organization_id):
        with self.database.transaction() as c: cur=c.execute("UPDATE event_projects SET revoked_at=%s WHERE project_key_id=%s AND organization_id=%s AND revoked_at IS NULL",(int(time.time()),project_key_id,organization_id))
        return cur.rowcount == 1

    def list_events(self, user_id, organization_id, project_id=None, limit=100):
        query = "SELECT event_id,project_id,timestamp,event_type,environment,release,fingerprint,trace_id,span_id,run_id,dataset_version,payload FROM events WHERE organization_id=%s"; params=[organization_id]
        if project_id: query += " AND project_id=%s"; params.append(project_id)
        query += " ORDER BY timestamp DESC LIMIT %s"; params.append(max(1, min(int(limit), 1000)))
        with self.database.connection() as c: rows=c.execute(query, params).fetchall()
        return [{"event_id":r[0],"project_id":r[1],"timestamp":r[2],"event_type":r[3],"environment":r[4],"release":r[5],"fingerprint":r[6],"trace_id":r[7],"span_id":r[8],"run_id":r[9],"dataset_version":r[10],"payload":r[11] if isinstance(r[11],dict) else json.loads(r[11] or "{}")} for r in rows]

    def create_release(self, data):
        release_id=data.get("release_id") or "rel_"+uuid.uuid4().hex; now=int(time.time())
        with self.database.transaction() as c: c.execute("INSERT INTO releases(release_id,organization_id,project_id,name,commit_sha,repository,branch,dataset_version,environment,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",(release_id,data["organization_id"],data["project_id"],data.get("name") or release_id,data.get("commit_sha"),data.get("repository"),data.get("branch"),data.get("dataset_version"),data.get("environment"),now))
        return {**data,"release_id":release_id,"created_at":now}

    def create_deployment(self, data):
        deployment_id=data.get("deployment_id") or "dep_"+uuid.uuid4().hex; now=int(time.time())
        with self.database.transaction() as c: c.execute("INSERT INTO deployments(deployment_id,release_id,organization_id,project_id,environment,status,deployed_by,started_at,metadata) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)",(deployment_id,data["release_id"],data["organization_id"],data["project_id"],data["environment"],data.get("status") or "started",data.get("deployed_by"),now,json.dumps(data.get("metadata") or {})))
        return {**data,"deployment_id":deployment_id,"started_at":now}

    def list_releases(self, organization_id, project_id, limit=100):
        with self.database.connection() as c: rows=c.execute("SELECT release_id,name,commit_sha,repository,branch,dataset_version,environment,created_at,first_seen,last_seen FROM releases WHERE organization_id=%s AND project_id=%s ORDER BY created_at DESC LIMIT %s",(organization_id,project_id,max(1,min(int(limit),1000)))).fetchall()
        keys=("release_id","name","commit_sha","repository","branch","dataset_version","environment","created_at","first_seen","last_seen"); return [dict(zip(keys,r)) for r in rows]

    def list_trace(self, organization_id, project_id, trace_id):
        with self.database.connection() as c:
            t=c.execute("SELECT trace_id,run_id,environment,release,sampled,start_time,end_time FROM traces WHERE trace_id=%s AND organization_id=%s AND project_id=%s",(trace_id,organization_id,project_id)).fetchone(); rows=c.execute("SELECT span_id,parent_span_id,name,kind,status,start_time,end_time,attributes FROM spans WHERE trace_id=%s AND organization_id=%s AND project_id=%s ORDER BY start_time",(trace_id,organization_id,project_id)).fetchall()
        return {"trace":dict(zip(("trace_id","run_id","environment","release","sampled","start_time","end_time"),t)) if t else None,"spans":[dict(zip(("span_id","parent_span_id","name","kind","status","start_time","end_time","attributes"),r)) for r in rows]}
