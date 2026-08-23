from __future__ import annotations

import json
from typing import Optional

from ..storage import Storage


class SQLiteRunRepository:
    """Run repository backed by the existing, compatibility-safe SQLite store."""

    def scope_exists(self, org_id, team_id, project_id):
        Storage.init()
        return Storage.scope_exists(org_id, team_id, project_id)

    def insert_run(self, run_id, framework, config, env, owner_id, org_id, team_id, project_id):
        Storage.init()
        Storage.insert_run(run_id, framework, config, env, owner_id, org_id, team_id, project_id)

    def mark_run_status(self, run_id, status, reason=None, failure_context=None):
        Storage.init()
        Storage.mark_run_status(run_id, status, reason, failure_context)

    def get_run_config(self, run_id) -> Optional[dict]:
        Storage.init()
        row = Storage._conn.execute("SELECT config FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return json.loads(row[0] or "{}") if row else None

    def update_run_config(self, run_id, config):
        Storage.init()
        Storage._conn.execute("UPDATE runs SET config=? WHERE run_id=?", (config, run_id))
        Storage._conn.commit()
