from __future__ import annotations

import hashlib
import json
import time

from ..storage import Storage


class SQLiteIssueRepository:
    def __getattr__(self, name): return getattr(Storage, name)


class PostgresIssueRepository:
    def __init__(self, database):
        self.database = database
        self.database.migrate()

    def upsert_issue(self, run_id, fingerprint, title, dimensions, step=None):
        with self.database.transaction() as c:
            run = c.execute("SELECT owner_id,org_id,team_id,project_id FROM runs WHERE run_id=%s", (run_id,)).fetchone()
            if not run: return None
            issue_id = "iss_" + hashlib.sha256(f"{fingerprint}:{run[1]}:{run[3]}".encode()).hexdigest()[:24]
            now = int(time.time())
            c.execute("INSERT INTO issue_groups(issue_id,fingerprint,title,owner_id,org_id,team_id,project_id,first_seen,last_seen,dimensions) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT (fingerprint) DO UPDATE SET last_seen=EXCLUDED.last_seen,title=EXCLUDED.title", (issue_id,fingerprint,title[:500],run[0],run[1],run[2],run[3],now,now,json.dumps(dimensions or {})))
            c.execute("INSERT INTO run_issues(run_id,issue_id,step,created_at) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (run_id,issue_id,step if step is not None else -1,now))
            c.execute("UPDATE issue_groups SET occurrence_count=(SELECT count(*) FROM run_issues WHERE issue_id=%s) WHERE issue_id=%s", (issue_id,issue_id))
            return issue_id

    def _rows(self, rows):
        result=[]
        for r in rows:
            result.append({"issue_id":r[0],"fingerprint":r[1],"title":r[2],"owner_id":r[3],"org_id":r[4],"team_id":r[5],"project_id":r[6],"first_seen":r[7],"last_seen":r[8],"occurrence_count":r[9],"status":r[10],"dimensions":r[11] if isinstance(r[11],dict) else json.loads(r[11] or "{}")})
        return result

    def list_issues(self, limit=100):
        with self.database.connection() as c: rows=c.execute("SELECT issue_id,fingerprint,title,owner_id,org_id,team_id,project_id,first_seen,last_seen,occurrence_count,status,dimensions FROM issue_groups ORDER BY last_seen DESC LIMIT %s", (max(1,min(limit,1000)),)).fetchall()
        return self._rows(rows)

    def list_issues_for_user(self, user_id, limit=100):
        with self.database.connection() as c: rows=c.execute("SELECT DISTINCT i.issue_id,i.fingerprint,i.title,i.owner_id,i.org_id,i.team_id,i.project_id,i.first_seen,i.last_seen,i.occurrence_count,i.status,i.dimensions FROM issue_groups i JOIN run_issues ri ON ri.issue_id=i.issue_id JOIN runs r ON r.run_id=ri.run_id WHERE r.owner_id=%s OR EXISTS (SELECT 1 FROM memberships m WHERE m.user_id=%s AND m.status='active' AND m.org_id=r.org_id AND (m.team_id IS NULL AND m.project_id IS NULL OR m.project_id=r.project_id OR m.team_id=r.team_id AND m.project_id IS NULL)) ORDER BY i.last_seen DESC LIMIT %s", (user_id,user_id,max(1,min(limit,1000)))).fetchall()
        return self._rows(rows)

    def issue_runs(self, issue_id):
        with self.database.connection() as c: rows=c.execute("SELECT run_id,step,created_at FROM run_issues WHERE issue_id=%s ORDER BY created_at DESC", (issue_id,)).fetchall()
        return [{"run_id":r[0],"step":r[1],"created_at":r[2]} for r in rows]

    def issue_runs_for_user(self, issue_id, user_id):
        with self.database.connection() as c: rows=c.execute("SELECT ri.run_id,ri.step,ri.created_at FROM run_issues ri JOIN runs r ON r.run_id=ri.run_id WHERE ri.issue_id=%s AND (r.owner_id=%s OR EXISTS (SELECT 1 FROM memberships m WHERE m.user_id=%s AND m.status='active' AND m.org_id=r.org_id)) ORDER BY ri.created_at DESC", (issue_id,user_id,user_id)).fetchall()
        return [{"run_id":r[0],"step":r[1],"created_at":r[2]} for r in rows]
