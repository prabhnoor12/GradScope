from __future__ import annotations

import json
from typing import Optional

from ..postgres import PostgresDatabase


class PostgresRunRepository:
    """PostgreSQL implementation of the run lifecycle repository."""

    def __init__(self, database: PostgresDatabase):
        self.database = database
        self.database.migrate()

    def scope_exists(self, org_id, team_id, project_id):
        if not any((org_id, team_id, project_id)):
            return True
        with self.database.connection() as conn:
            if org_id and not conn.execute("SELECT 1 FROM organizations WHERE org_id=%s AND status='active'", (org_id,)).fetchone():
                return False
            if team_id and not conn.execute("SELECT 1 FROM teams WHERE team_id=%s AND org_id=%s", (team_id, org_id)).fetchone():
                return False
            if project_id and not conn.execute("SELECT 1 FROM projects WHERE project_id=%s AND org_id=%s", (project_id, org_id)).fetchone():
                return False
            return True

    def insert_run(self, run_id, framework, config, env, owner_id, org_id, team_id, project_id):
        with self.database.transaction() as conn:
            conn.execute(
                "INSERT INTO runs(run_id, ts, framework, config, env, owner_id, org_id, team_id, project_id, status) "
                "VALUES (%s, extract(epoch from now())::bigint, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s)",
                (run_id, framework, config or "{}", env or "{}", owner_id, org_id, team_id, project_id, "created"),
            )

    def mark_run_status(self, run_id, status, reason=None, failure_context=None):
        with self.database.transaction() as conn:
            conn.execute("UPDATE runs SET status=%s WHERE run_id=%s", (status, run_id))

    def get_run_config(self, run_id) -> Optional[dict]:
        with self.database.connection() as conn:
            row = conn.execute("SELECT config FROM runs WHERE run_id=%s", (run_id,)).fetchone()
        if not row:
            return None
        return row[0] if isinstance(row[0], dict) else json.loads(row[0] or "{}")

    def update_run_config(self, run_id, config):
        with self.database.transaction() as conn:
            conn.execute("UPDATE runs SET config=%s::jsonb WHERE run_id=%s", (config, run_id))
