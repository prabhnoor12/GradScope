import os
import sqlite3
import threading
import time
import queue
import json
import logging
import uuid
from typing import List, Tuple, Optional, Callable, Dict, Any
from .utils import ensure_dir
from .config import get_config


logger = logging.getLogger(__name__)


class Storage:
    _db_path = None
    _conn = None
    _lock = threading.Lock()
    _listeners: List[Callable[[str, Dict], None]] = []
    SCHEMA_VERSION = 7
    _write_queue = None
    _writer_thread = None
    _writer_stop = None
    _writer_error = None
    _batch_size = 500
    _batch_wait_seconds = 0.1
    _write_batches = 0
    _write_events = 0
    _write_failures = 0
    _dropped_events = 0
    _last_write_latency_ms = None
    _last_write_at = None

    @classmethod
    def init(cls):
        if cls._conn is not None:
            return
        cls._stop_writer()
        if cls._db_path is None:
            cfg = get_config()
            cls._db_path = cfg.db_path or os.environ.get("GRADSCOPE_DB") or os.path.join(os.getcwd(), ".gradscope", "gradscope.db")
        ensure_dir(os.path.dirname(cls._db_path))
        cls._conn = sqlite3.connect(cls._db_path, check_same_thread=False)
        cls._conn.execute("PRAGMA foreign_keys=ON")
        cls._conn.execute("PRAGMA journal_mode=WAL;")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS users (user_id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, role TEXT NOT NULL, api_key_hash TEXT NOT NULL, created_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS service_accounts (service_id TEXT PRIMARY KEY, name TEXT NOT NULL, key_hash TEXT NOT NULL, scopes TEXT NOT NULL, org_id TEXT, created_at INTEGER NOT NULL, expires_at INTEGER, revoked_at INTEGER)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS audit_events (event_id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT, resource_id TEXT, organization_id TEXT, metadata TEXT NOT NULL, ip_address TEXT, user_agent TEXT, created_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS api_keys (key_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL, key_type TEXT NOT NULL, key_hash TEXT NOT NULL, scopes TEXT NOT NULL, organization_id TEXT, created_at INTEGER NOT NULL, last_used_at INTEGER, expires_at INTEGER, revoked_at INTEGER, created_by TEXT, allowed_ips TEXT)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS invitations (invitation_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL, email TEXT NOT NULL, role TEXT NOT NULL, team_id TEXT, project_id TEXT, token_hash TEXT UNIQUE NOT NULL, expires_at INTEGER NOT NULL, accepted_at INTEGER, revoked_at INTEGER, invited_by TEXT NOT NULL, created_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS organizations (org_id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT UNIQUE NOT NULL, created_at INTEGER NOT NULL, owner_id TEXT, status TEXT NOT NULL DEFAULT 'active')")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS teams (team_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, name TEXT NOT NULL, slug TEXT NOT NULL, created_at INTEGER NOT NULL, UNIQUE(org_id, slug))")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS projects (project_id TEXT PRIMARY KEY, org_id TEXT NOT NULL, team_id TEXT, name TEXT NOT NULL, slug TEXT NOT NULL, created_at INTEGER NOT NULL, UNIQUE(org_id, slug))")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS memberships (user_id TEXT NOT NULL, org_id TEXT NOT NULL, team_id TEXT, project_id TEXT, role TEXT NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'active', invited_by TEXT, PRIMARY KEY(user_id, org_id, team_id, project_id))")
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, ts INTEGER, framework TEXT, config TEXT, env TEXT)"
        )
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS grad_stats (run_id TEXT, step INTEGER, epoch INTEGER, name TEXT, norm REAL, mean REAL, max REAL)"
        )
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS weight_updates (run_id TEXT, step INTEGER, epoch INTEGER, name TEXT, update_norm REAL)"
        )
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS alerts (run_id TEXT, step INTEGER, epoch INTEGER, type TEXT, message TEXT, severity TEXT)"
        )
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS drift (run_id TEXT, epoch INTEGER, name TEXT, drift_norm REAL)"
        )
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS metrics (run_id TEXT, step INTEGER, epoch INTEGER, name TEXT, value REAL)"
        )
        cls._conn.execute(
            "CREATE TABLE IF NOT EXISTS run_events (id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts_ns INTEGER NOT NULL, step INTEGER, epoch INTEGER, event_type TEXT NOT NULL, severity TEXT NOT NULL, message TEXT, payload TEXT)"
        )
        cls._conn.execute("CREATE TABLE IF NOT EXISTS issue_groups (issue_id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, title TEXT NOT NULL, owner_id TEXT NOT NULL, org_id TEXT, team_id TEXT, project_id TEXT, first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL, occurrence_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', dimensions TEXT NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS run_issues (run_id TEXT NOT NULL, issue_id TEXT NOT NULL, step INTEGER, created_at INTEGER NOT NULL, PRIMARY KEY(run_id, issue_id, step))")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS interventions (intervention_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, cause_code TEXT, action_id TEXT NOT NULL, change TEXT NOT NULL, actor_id TEXT NOT NULL, baseline_score INTEGER NOT NULL, followup_run_id TEXT, followup_score INTEGER, outcome TEXT, notes TEXT, created_at INTEGER NOT NULL, completed_at INTEGER)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incidents (incident_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, fingerprint TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', severity TEXT NOT NULL, first_step INTEGER, last_step INTEGER, alert_count INTEGER NOT NULL DEFAULT 1, acknowledged_by TEXT, acknowledged_at INTEGER, resolved_by TEXT, resolved_at INTEGER, resolution TEXT, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, UNIQUE(run_id, fingerprint, status))")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS security_policies (organization_id TEXT PRIMARY KEY, retention_days INTEGER NOT NULL DEFAULT 365, encryption_mode TEXT NOT NULL DEFAULT 'managed', allowed_ips TEXT NOT NULL DEFAULT '[]', updated_by TEXT, updated_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS sessions (session_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, ip_address TEXT, user_agent TEXT, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, revoked_at INTEGER)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incident_history (history_id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL, actor_id TEXT NOT NULL, action TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incident_comments (comment_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, actor_id TEXT NOT NULL, body TEXT NOT NULL, created_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incident_watchers (incident_id TEXT NOT NULL, user_id TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(incident_id,user_id))")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incident_links (incident_id TEXT NOT NULL, link_type TEXT NOT NULL, link_value TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(incident_id,link_type,link_value))")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incident_sla (incident_id TEXT PRIMARY KEY, acknowledge_due_at INTEGER NOT NULL, resolve_due_at INTEGER NOT NULL, acknowledged_at INTEGER, resolved_at INTEGER, breached_at INTEGER, escalation_level INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS incident_reviews (incident_id TEXT PRIMARY KEY, reviewer_id TEXT NOT NULL, impact TEXT NOT NULL, root_cause TEXT NOT NULL, corrective_actions TEXT NOT NULL, followup TEXT, completed_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS integrations (integration_id TEXT PRIMARY KEY, organization_id TEXT, provider TEXT NOT NULL, endpoint TEXT NOT NULL, secret_ref TEXT, enabled INTEGER NOT NULL DEFAULT 1, event_types TEXT NOT NULL DEFAULT '[]', created_at INTEGER NOT NULL)")
        cls._conn.execute("CREATE TABLE IF NOT EXISTS integration_outbox (event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL, organization_id TEXT, incident_id TEXT, run_id TEXT, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, created_at INTEGER NOT NULL, delivered_at INTEGER)")
        if "followup_run_id" not in {row[1] for row in cls._conn.execute("PRAGMA table_info(interventions)").fetchall()}:
            cls._conn.execute("ALTER TABLE interventions ADD COLUMN followup_run_id TEXT")
        cls._migrate_runs_columns()
        cls._migrate_org_membership_columns()
        cls._migrate_schema()
        cls._migrate_alert_columns()
        cls._migrate_hierarchy_constraints()
        cls._ensure_integrity_triggers()
        cls._create_indexes()
        cls._conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_actor_created ON audit_events(actor_id, created_at)")
        cls._conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_org_created ON audit_events(organization_id, created_at)")
        cls._conn.execute("CREATE INDEX IF NOT EXISTS idx_api_keys_owner ON api_keys(owner_id)")
        cls._conn.execute("CREATE INDEX IF NOT EXISTS idx_api_keys_active ON api_keys(key_id, revoked_at, expires_at)")
        cls._conn.execute("CREATE INDEX IF NOT EXISTS idx_invitations_org ON invitations(organization_id, created_at)")
        cls._conn.commit()
        cls._start_writer()

    @classmethod
    def _start_writer(cls):
        cls._write_queue = queue.Queue(maxsize=50_000)
        cls._writer_stop = threading.Event()
        cls._writer_error = None
        cls._write_batches = 0
        cls._write_events = 0
        cls._write_failures = 0
        cls._dropped_events = 0
        cls._last_write_latency_ms = None
        cls._last_write_at = None
        cls._writer_thread = threading.Thread(target=cls._writer_loop, name="gradscope-storage", daemon=True)
        cls._writer_thread.start()

    @classmethod
    def _stop_writer(cls):
        if cls._writer_thread is None:
            return
        cls.flush_pending()
        cls._writer_stop.set()
        cls._writer_thread.join(timeout=5)
        cls._writer_thread = None
        cls._writer_stop = None
        cls._write_queue = None

    @classmethod
    def _enqueue(cls, kind: str, payload: Any) -> None:
        if cls._conn is None:
            cls.init()
        if cls._writer_error is not None:
            raise RuntimeError("GradScope storage writer failed") from cls._writer_error
        # Blocking briefly provides backpressure instead of silently losing
        # telemetry when a disk or database becomes slow.
        try:
            cls._write_queue.put((kind, payload), timeout=5)
        except queue.Full:
            cls._dropped_events += 1
            logger.error("GradScope storage queue is full; dropping %s event", kind)
            raise

    @classmethod
    def _writer_loop(cls):
        while not cls._writer_stop.is_set() or not cls._write_queue.empty():
            try:
                first = cls._write_queue.get(timeout=cls._batch_wait_seconds)
            except queue.Empty:
                continue
            batch = [first]
            while len(batch) < cls._batch_size:
                try:
                    batch.append(cls._write_queue.get_nowait())
                except queue.Empty:
                    break
            try:
                cls._write_batch(batch)
            except Exception as exc:
                with cls._lock:
                    try:
                        if cls._conn is not None:
                            cls._conn.rollback()
                    except Exception:
                        logger.exception("GradScope could not roll back failed storage batch")
                cls._writer_error = exc
                cls._write_failures += 1
                logger.exception("GradScope storage writer failed")
            finally:
                for _ in batch:
                    cls._write_queue.task_done()

    @classmethod
    def _write_batch(cls, batch):
        started = time.monotonic()
        notifications = []
        with cls._lock:
            for kind, payload in batch:
                if kind == "grad_stats":
                    cls._conn.executemany("INSERT INTO grad_stats(run_id, step, epoch, name, norm, mean, max) VALUES (?,?,?,?,?,?,?)", payload)
                    notifications.append(("grad_stats", {"count": len(payload), "run_id": payload[0][0] if payload else None}))
                elif kind == "weight_updates":
                    cls._conn.executemany("INSERT INTO weight_updates(run_id, step, epoch, name, update_norm) VALUES (?,?,?,?,?)", payload)
                    notifications.append(("weight_updates", {"count": len(payload), "run_id": payload[0][0] if payload else None}))
                elif kind == "metric":
                    run_id, step, epoch, name, value = payload
                    cls._conn.execute("INSERT INTO metrics(run_id, step, epoch, name, value) VALUES (?,?,?,?,?)", payload)
                    notifications.append(("metric", {"run_id": run_id, "step": step, "epoch": epoch, "name": name, "value": value}))
                elif kind == "drift":
                    cls._conn.executemany("INSERT INTO drift(run_id, epoch, name, drift_norm) VALUES (?,?,?,?)", payload)
                    notifications.append(("drift", {"count": len(payload), "run_id": payload[0][0] if payload else None}))
                elif kind == "alert":
                    run_id, step, epoch, type_, message, severity, evidence, confidence, dedupe_key = payload
                    cls._conn.execute("INSERT INTO alerts(run_id, step, epoch, type, message, severity, evidence, confidence, dedupe_key) VALUES (?,?,?,?,?,?,?,?,?)", payload)
                    try:
                        evidence_obj = json.loads(evidence or "{}")
                    except (TypeError, ValueError):
                        evidence_obj = {}
                    notifications.append(("alert", {"run_id": run_id, "step": step, "epoch": epoch, "type": type_, "message": message, "severity": severity, "evidence": evidence_obj, "confidence": confidence, "dedupe_key": dedupe_key}))
                elif kind == "timeline":
                    run_id, ts_ns, step, epoch, event_type, severity, message, payload_json = payload
                    cls._conn.execute("INSERT INTO run_events(run_id, ts_ns, step, epoch, event_type, severity, message, payload) VALUES (?,?,?,?,?,?,?,?)", payload)
            cls._conn.commit()
        cls._write_batches += 1
        cls._write_events += len(batch)
        cls._last_write_latency_ms = (time.monotonic() - started) * 1000.0
        cls._last_write_at = time.time()
        for event, payload in notifications:
            if event == "alert":
                try:
                    import sys
                    sys.stderr.write(f"[GradScope][{payload['severity']}] {payload['type']}: {payload['message']} (step={payload['step']} epoch={payload['epoch']})\n")
                except Exception:
                    pass
            cls._notify(event, payload)

    @classmethod
    def _safe_notify(cls, event: str, payload: Dict):
        try:
            cls._notify(event, payload)
        except Exception:
            logger.exception("GradScope internal notification failed: %s", event)

    @classmethod
    def flush_pending(cls):
        if cls._write_queue is not None:
            cls._write_queue.join()
        if cls._writer_error is not None:
            raise RuntimeError("GradScope storage writer failed") from cls._writer_error

    @classmethod
    def _migrate_runs_columns(cls):
        cur = cls._conn.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cur.fetchall()}
        if "name" not in cols:
            cls._conn.execute("ALTER TABLE runs ADD COLUMN name TEXT")
        if "tags" not in cols:
            cls._conn.execute("ALTER TABLE runs ADD COLUMN tags TEXT")

    @classmethod
    def _migrate_org_membership_columns(cls):
        org_cols = {row[1] for row in cls._conn.execute("PRAGMA table_info(organizations)").fetchall()}
        if "owner_id" not in org_cols:
            cls._conn.execute("ALTER TABLE organizations ADD COLUMN owner_id TEXT")
        if "status" not in org_cols:
            cls._conn.execute("ALTER TABLE organizations ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        membership_cols = {row[1] for row in cls._conn.execute("PRAGMA table_info(memberships)").fetchall()}
        if "status" not in membership_cols:
            cls._conn.execute("ALTER TABLE memberships ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        if "invited_by" not in membership_cols:
            cls._conn.execute("ALTER TABLE memberships ADD COLUMN invited_by TEXT")

    @classmethod
    def _migrate_schema(cls):
        cur = cls._conn.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cur.fetchall()}
        additions = {"status": "TEXT NOT NULL DEFAULT 'running'", "started_at": "INTEGER", "finished_at": "INTEGER", "last_heartbeat": "INTEGER", "owner_id": "TEXT NOT NULL DEFAULT 'local'", "failure_context": "TEXT", "org_id": "TEXT", "team_id": "TEXT", "project_id": "TEXT"}
        for name, definition in additions.items():
            if name not in cols:
                cls._conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {definition}")
        cls._conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES ('schema_version', ?)", (str(cls.SCHEMA_VERSION),))
        cls._conn.execute("UPDATE runs SET started_at=COALESCE(started_at, ts), last_heartbeat=COALESCE(last_heartbeat, ts) WHERE status IS NULL")

    @classmethod
    def _migrate_alert_columns(cls):
        cur = cls._conn.execute("PRAGMA table_info(alerts)")
        cols = {row[1] for row in cur.fetchall()}
        for name, definition in {"evidence": "TEXT", "confidence": "REAL", "dedupe_key": "TEXT"}.items():
            if name not in cols:
                cls._conn.execute(f"ALTER TABLE alerts ADD COLUMN {name} {definition}")

    @classmethod
    def _migrate_hierarchy_constraints(cls):
        """Normalize legacy nullable membership keys before enforcing uniqueness.

        SQLite considers NULL values distinct in a normal UNIQUE constraint, so
        the membership primary key did not prevent duplicate organization,
        team, or project grants. Keep the newest row for each logical scope,
        then enforce uniqueness with COALESCE expressions.
        """
        cls._conn.execute(
            "DELETE FROM memberships WHERE rowid NOT IN ("
            "SELECT MAX(rowid) FROM memberships "
            "GROUP BY user_id, org_id, COALESCE(team_id, ''), COALESCE(project_id, '')"
            ")"
        )
        cls._conn.execute(
            "DELETE FROM run_issues WHERE rowid NOT IN ("
            "SELECT MAX(rowid) FROM run_issues "
            "GROUP BY run_id, issue_id, COALESCE(step, -1)"
            ")"
        )

    @classmethod
    def _create_indexes(cls):
        for sql in (
            "CREATE INDEX IF NOT EXISTS idx_runs_ts ON runs(ts DESC)",
            "CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status)",
            "CREATE INDEX IF NOT EXISTS idx_runs_owner ON runs(owner_id)",
            "CREATE INDEX IF NOT EXISTS idx_runs_org ON runs(org_id)",
            "CREATE INDEX IF NOT EXISTS idx_runs_team ON runs(team_id)",
            "CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project_id)",
            "CREATE INDEX IF NOT EXISTS idx_grad_stats_run_epoch ON grad_stats(run_id, epoch)",
            "CREATE INDEX IF NOT EXISTS idx_grad_stats_run_name ON grad_stats(run_id, name)",
            "CREATE INDEX IF NOT EXISTS idx_updates_run_step ON weight_updates(run_id, step)",
            "CREATE INDEX IF NOT EXISTS idx_alerts_run_step ON alerts(run_id, step)",
            "CREATE INDEX IF NOT EXISTS idx_metrics_run_name_step ON metrics(run_id, name, step)",
            "CREATE INDEX IF NOT EXISTS idx_drift_run_epoch ON drift(run_id, epoch)",
            "CREATE INDEX IF NOT EXISTS idx_run_events_run_id ON run_events(run_id, id)",
            "CREATE INDEX IF NOT EXISTS idx_memberships_user ON memberships(user_id, org_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_memberships_scope ON memberships(org_id, team_id, project_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_memberships_logical_scope ON memberships(user_id, org_id, COALESCE(team_id, ''), COALESCE(project_id, ''))",
            "CREATE INDEX IF NOT EXISTS idx_issue_groups_scope ON issue_groups(org_id, team_id, project_id)",
            "CREATE INDEX IF NOT EXISTS idx_issue_groups_last_seen ON issue_groups(last_seen DESC)",
            "CREATE INDEX IF NOT EXISTS idx_run_issues_issue ON run_issues(issue_id, run_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_run_issues_occurrence ON run_issues(run_id, issue_id, COALESCE(step, -1))",
        ):
            cls._conn.execute(sql)

    @classmethod
    def _ensure_integrity_triggers(cls):
        triggers = (
            ("trg_teams_org", "BEFORE INSERT ON teams", "NEW.org_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM organizations WHERE org_id=NEW.org_id)", "organization not found"),
            ("trg_projects_org", "BEFORE INSERT ON projects", "NOT EXISTS (SELECT 1 FROM organizations WHERE org_id=NEW.org_id)", "organization not found"),
            ("trg_projects_team", "BEFORE INSERT ON projects", "NEW.team_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM teams WHERE team_id=NEW.team_id AND org_id=NEW.org_id)", "team not found in organization"),
            ("trg_memberships_user", "BEFORE INSERT ON memberships", "NOT EXISTS (SELECT 1 FROM users WHERE user_id=NEW.user_id)", "user not found"),
            ("trg_memberships_org", "BEFORE INSERT ON memberships", "NOT EXISTS (SELECT 1 FROM organizations WHERE org_id=NEW.org_id)", "organization not found"),
            ("trg_memberships_project", "BEFORE INSERT ON memberships", "NEW.project_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM projects WHERE project_id=NEW.project_id AND org_id=NEW.org_id)", "project not found in organization"),
            ("trg_runs_org", "BEFORE INSERT ON runs", "NEW.org_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM organizations WHERE org_id=NEW.org_id)", "organization not found"),
            ("trg_runs_team", "BEFORE INSERT ON runs", "NEW.team_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM teams WHERE team_id=NEW.team_id AND org_id=NEW.org_id)", "team not found in organization"),
            ("trg_runs_project", "BEFORE INSERT ON runs", "NEW.project_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM projects WHERE project_id=NEW.project_id AND org_id=NEW.org_id)", "project not found in organization"),
            ("trg_run_issues_run", "BEFORE INSERT ON run_issues", "NOT EXISTS (SELECT 1 FROM runs WHERE run_id=NEW.run_id)", "run not found"),
            ("trg_service_accounts_org", "BEFORE INSERT ON service_accounts", "NEW.org_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM organizations WHERE org_id=NEW.org_id)", "organization not found"),
            ("trg_invitations_org", "BEFORE INSERT ON invitations", "NOT EXISTS (SELECT 1 FROM organizations WHERE org_id=NEW.organization_id)", "organization not found"),
        )
        for name, timing, condition, message in triggers:
            cls._conn.execute(f"CREATE TRIGGER IF NOT EXISTS {name} {timing} BEGIN SELECT CASE WHEN {condition} THEN RAISE(ABORT, '{message}') END; END")

    @classmethod
    def insert_run(cls, run_id: str, framework: str, config: str, env: str, owner_id: str = "local", org_id: Optional[str] = None, team_id: Optional[str] = None, project_id: Optional[str] = None):
        if not cls.scope_exists(org_id, team_id, project_id):
            raise ValueError("invalid organization, team, or project scope")
        with cls._lock:
            cls._conn.execute(
                "INSERT INTO runs(run_id, ts, framework, config, env, status, started_at, last_heartbeat, owner_id, org_id, team_id, project_id) VALUES (?, strftime('%s','now'), ?, ?, ?, 'created', strftime('%s','now'), strftime('%s','now'), ?, ?, ?, ?)",
                (run_id, framework, config, env, owner_id, org_id, team_id, project_id),
            )
            cls._conn.commit()
        cls.record_event(run_id, "run_started", step=0, severity="info", payload={"framework": framework})
        cls._safe_notify("run_started", {"run_id": run_id, "framework": framework})

    @classmethod
    def run_exists(cls, run_id: str) -> bool:
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().run_exists(run_id)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone() is not None

    @classmethod
    def get_run_status(cls, run_id: str) -> Optional[str]:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return row[0] if row else None

    @classmethod
    def get_run_owner(cls, run_id: str) -> Optional[str]:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT owner_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return row[0] if row else None

    @classmethod
    def get_failure_context(cls, run_id: str) -> Optional[Dict[str, Any]]:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT failure_context FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not row or not row[0]:
            return None
        try:
            return json.loads(row[0])
        except (TypeError, ValueError):
            logger.warning("Invalid failure context stored for run %s", run_id)
            return None

    @classmethod
    def ensure_user(cls, user_id: str, username: str, api_key_hash: str, role: str = "viewer") -> None:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cls._conn.execute(
                "INSERT INTO users(user_id, username, role, api_key_hash, created_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(username) DO UPDATE SET role=excluded.role, api_key_hash=excluded.api_key_hash",
                (user_id, username, role, api_key_hash, int(time.time())),
            )
            cls._conn.commit()

    @classmethod
    def insert_user(cls, user_id: str, username: str, api_key_hash: str, role: str = "viewer") -> None:
        """Insert a new user without silently replacing an existing identity."""
        if cls._conn is None:
            cls.init()
        with cls._lock:
            try:
                cls._conn.execute(
                    "INSERT INTO users(user_id, username, role, api_key_hash, created_at) VALUES (?,?,?,?,?)",
                    (user_id, username, role, api_key_hash, int(time.time())),
                )
                cls._conn.commit()
            except sqlite3.IntegrityError as exc:
                cls._conn.rollback()
                raise ValueError("username already exists") from exc

    @classmethod
    def update_user_key(cls, user_id: str, api_key_hash: str) -> bool:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cur = cls._conn.execute("UPDATE users SET api_key_hash=? WHERE user_id=?", (api_key_hash, user_id))
            cls._conn.commit()
        return cur.rowcount == 1

    @classmethod
    def delete_user(cls, user_id: str) -> bool:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cur = cls._conn.execute("DELETE FROM users WHERE user_id=?", (user_id,))
            cls._conn.commit()
        return cur.rowcount == 1

    @classmethod
    def find_user_keys(cls):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT user_id, username, role, api_key_hash FROM users").fetchall()

    @classmethod
    def append_audit_event(cls, actor_id: str, action: str, resource_type=None, resource_id=None, organization_id=None, metadata=None, ip_address=None, user_agent=None) -> int:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cur = cls._conn.execute(
                "INSERT INTO audit_events(actor_id, action, resource_type, resource_id, organization_id, metadata, ip_address, user_agent, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (actor_id, action, resource_type, resource_id, organization_id, json.dumps(metadata or {}, separators=(",", ":")), ip_address, user_agent, int(time.time())),
            )
            cls._conn.commit()
            return int(cur.lastrowid)

    @classmethod
    def create_intervention(cls, intervention_id, run_id, cause_code, action_id, change, actor_id, baseline_score, notes=None):
        if cls._conn is None: cls.init()
        with cls._lock:
            cls._conn.execute("INSERT INTO interventions(intervention_id,run_id,cause_code,action_id,change,actor_id,baseline_score,notes,created_at) VALUES (?,?,?,?,?,?,?,?,?)", (intervention_id,run_id,cause_code,action_id,change,actor_id,baseline_score,notes,int(time.time())))
            cls._conn.commit()

    @classmethod
    def complete_intervention(cls, intervention_id, followup_score, outcome, notes=None, followup_run_id=None):
        if cls._conn is None: cls.init()
        with cls._lock:
            cur = cls._conn.execute("UPDATE interventions SET followup_run_id=COALESCE(?,followup_run_id),followup_score=?,outcome=?,notes=COALESCE(?,notes),completed_at=? WHERE intervention_id=? AND completed_at IS NULL", (followup_run_id,followup_score,outcome,notes,int(time.time()),intervention_id))
            cls._conn.commit()
            return cur.rowcount > 0

    @classmethod
    def list_interventions(cls, run_id):
        if cls._conn is None: cls.init()
        with cls._lock:
            rows = cls._conn.execute("SELECT intervention_id,run_id,cause_code,action_id,change,actor_id,baseline_score,followup_run_id,followup_score,outcome,notes,created_at,completed_at FROM interventions WHERE run_id=? ORDER BY created_at DESC", (run_id,)).fetchall()
        keys = ("intervention_id","run_id","cause_code","action_id","change","actor_id","baseline_score","followup_run_id","followup_score","outcome","notes","created_at","completed_at")
        return [dict(zip(keys,row)) for row in rows]

    @classmethod
    def get_intervention(cls, intervention_id):
        if cls._conn is None: cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT intervention_id,run_id,cause_code,action_id,change,actor_id,baseline_score,followup_run_id,followup_score,outcome,notes,created_at,completed_at FROM interventions WHERE intervention_id=?", (intervention_id,)).fetchone()
        if not row: return None
        keys = ("intervention_id","run_id","cause_code","action_id","change","actor_id","baseline_score","followup_run_id","followup_score","outcome","notes","created_at","completed_at")
        return dict(zip(keys,row))

    @classmethod
    def insert_api_key(cls, key_id: str, owner_id: str, name: str, key_type: str, key_hash: str, scopes: str, organization_id=None, expires_at=None, created_by=None, allowed_ips=None):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cls._conn.execute("INSERT INTO api_keys(key_id, owner_id, name, key_type, key_hash, scopes, organization_id, created_at, last_used_at, expires_at, revoked_at, created_by, allowed_ips) VALUES (?,?,?,?,?,?,?, ?,NULL,?,NULL,?,?)", (key_id, owner_id, name, key_type, key_hash, scopes, organization_id, int(time.time()), expires_at, created_by, allowed_ips))
            cls._conn.commit()

    @classmethod
    def find_api_key(cls, key_id: str):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT k.key_id, k.owner_id, k.name, k.key_type, k.key_hash, k.scopes, k.organization_id, k.expires_at, k.revoked_at, k.allowed_ips, u.username, u.role FROM api_keys k LEFT JOIN users u ON u.user_id=k.owner_id WHERE k.key_id=?", (key_id,)).fetchone()

    @classmethod
    def touch_api_key(cls, key_id: str):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cls._conn.execute("UPDATE api_keys SET last_used_at=? WHERE key_id=? AND revoked_at IS NULL", (int(time.time()), key_id))
            cls._conn.commit()

    @classmethod
    def revoke_api_key_record(cls, key_id: str) -> bool:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cur = cls._conn.execute("UPDATE api_keys SET revoked_at=? WHERE key_id=? AND revoked_at IS NULL", (int(time.time()), key_id))
            cls._conn.commit()
            return cur.rowcount == 1

    @classmethod
    def revoke_owner_api_keys(cls, owner_id: str):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cls._conn.execute("UPDATE api_keys SET revoked_at=? WHERE owner_id=? AND revoked_at IS NULL", (int(time.time()), owner_id))
            cls._conn.commit()

    @classmethod
    def list_api_keys(cls, owner_id=None):
        if cls._conn is None:
            cls.init()
        query = "SELECT key_id, owner_id, name, key_type, scopes, organization_id, created_at, last_used_at, expires_at, revoked_at, created_by FROM api_keys"
        params = []
        if owner_id is not None:
            query += " WHERE owner_id=?"
            params.append(owner_id)
        query += " ORDER BY created_at DESC"
        with cls._lock:
            return cls._conn.execute(query, params).fetchall()

    @classmethod
    def create_invitation(cls, invitation_id, organization_id, email, role, token_hash, expires_at, invited_by, team_id=None, project_id=None):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cls._conn.execute("INSERT INTO invitations(invitation_id, organization_id, email, role, team_id, project_id, token_hash, expires_at, accepted_at, revoked_at, invited_by, created_at) VALUES (?,?,?,?,?,?,?, ?,NULL,NULL,?,?)", (invitation_id, organization_id, email, role, team_id, project_id, token_hash, expires_at, invited_by, int(time.time())))
            cls._conn.commit()

    @classmethod
    def find_invitation_by_token_hash(cls, token_hash):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT invitation_id, organization_id, email, role, team_id, project_id, expires_at, accepted_at, revoked_at, invited_by FROM invitations WHERE token_hash=?", (token_hash,)).fetchone()

    @classmethod
    def accept_invitation(cls, invitation_id):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT organization_id, email, role, team_id, project_id, expires_at, accepted_at, revoked_at, invited_by FROM invitations WHERE invitation_id=?", (invitation_id,)).fetchone()
            if row is None or row[6] is not None or row[7] is not None or row[5] <= int(time.time()):
                return None
            cur = cls._conn.execute("UPDATE invitations SET accepted_at=? WHERE invitation_id=? AND accepted_at IS NULL AND revoked_at IS NULL", (int(time.time()), invitation_id))
            cls._conn.commit()
            if cur.rowcount != 1:
                return None
            return {"organization_id": row[0], "email": row[1], "role": row[2], "team_id": row[3], "project_id": row[4], "invited_by": row[8]}

    @classmethod
    def revoke_invitation(cls, invitation_id):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cur = cls._conn.execute("UPDATE invitations SET revoked_at=? WHERE invitation_id=? AND accepted_at IS NULL AND revoked_at IS NULL", (int(time.time()), invitation_id))
            cls._conn.commit()
            return cur.rowcount == 1

    @classmethod
    def list_audit_events(cls, actor_id=None, organization_id=None, limit=100):
        if cls._conn is None:
            cls.init()
        query = "SELECT event_id, actor_id, action, resource_type, resource_id, organization_id, metadata, ip_address, user_agent, created_at FROM audit_events WHERE 1=1"
        params = []
        if actor_id is not None:
            query += " AND actor_id=?"
            params.append(actor_id)
        if organization_id is not None:
            query += " AND organization_id=?"
            params.append(organization_id)
        query += " ORDER BY event_id DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        with cls._lock:
            rows = cls._conn.execute(query, params).fetchall()
        result = []
        for event_id, actor, action, typ, rid, org, metadata, ip, agent, created in rows:
            try:
                metadata = json.loads(metadata or "{}")
            except (TypeError, ValueError):
                metadata = {"_invalid_metadata": True}
            result.append({"event_id": event_id, "actor_id": actor, "action": action, "resource_type": typ, "resource_id": rid, "organization_id": org, "metadata": metadata, "ip_address": ip, "user_agent": agent, "created_at": created})
        return result

    @classmethod
    def insert_service_account(cls, service_id: str, name: str, key_hash: str, scopes: str, org_id: Optional[str] = None, expires_at: Optional[int] = None):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cls._conn.execute("INSERT INTO service_accounts(service_id, name, key_hash, scopes, org_id, created_at, expires_at, revoked_at) VALUES (?,?,?,?,?,?,?,NULL)", (service_id, name, key_hash, scopes, org_id, int(time.time()), expires_at))
            cls._conn.commit()

    @classmethod
    def find_service_keys(cls):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT service_id, name, key_hash, scopes, org_id, expires_at, revoked_at FROM service_accounts WHERE revoked_at IS NULL").fetchall()

    @classmethod
    def revoke_service_account(cls, service_id: str) -> bool:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            cur = cls._conn.execute("UPDATE service_accounts SET revoked_at=? WHERE service_id=? AND revoked_at IS NULL", (int(time.time()), service_id))
            cls._conn.execute("UPDATE api_keys SET revoked_at=? WHERE key_id=? AND revoked_at IS NULL", (int(time.time()), service_id))
            cls._conn.commit()
            return cur.rowcount == 1

    @classmethod
    def list_users(cls):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT user_id, username, role, created_at FROM users ORDER BY created_at").fetchall()

    @classmethod
    def create_organization(cls, org_id: str, name: str, slug: str, owner_id: Optional[str] = None) -> None:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            try:
                cls._conn.execute("INSERT INTO organizations(org_id, name, slug, created_at, owner_id) VALUES (?,?,?,?,?)", (org_id, name, slug, int(time.time()), owner_id))
                cls._conn.commit()
            except sqlite3.IntegrityError as exc:
                cls._conn.rollback()
                raise ValueError("organization slug already exists") from exc

    @classmethod
    def list_organizations(cls):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT org_id, name, slug, created_at FROM organizations ORDER BY created_at").fetchall()

    @classmethod
    def list_organizations_for_user(cls, user_id: str):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute(
                "SELECT o.org_id, o.name, o.slug, o.created_at FROM organizations o "
                "JOIN memberships m ON m.org_id=o.org_id "
                "WHERE m.user_id=? AND m.status='active' AND o.status='active' ORDER BY o.created_at",
                (user_id,),
            ).fetchall()

    @classmethod
    def create_team(cls, team_id: str, org_id: str, name: str, slug: str) -> None:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            if cls._conn.execute("SELECT 1 FROM organizations WHERE org_id=?", (org_id,)).fetchone() is None:
                raise ValueError("organization not found")
            try:
                cls._conn.execute("INSERT INTO teams(team_id, org_id, name, slug, created_at) VALUES (?,?,?,?,?)", (team_id, org_id, name, slug, int(time.time())))
                cls._conn.commit()
            except sqlite3.IntegrityError as exc:
                cls._conn.rollback()
                raise ValueError("team slug already exists in organization") from exc

    @classmethod
    def list_teams(cls, org_id: str):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT team_id, org_id, name, slug, created_at FROM teams WHERE org_id=? ORDER BY created_at", (org_id,)).fetchall()

    @classmethod
    def create_project(cls, project_id: str, org_id: str, team_id: Optional[str], name: str, slug: str) -> None:
        if cls._conn is None:
            cls.init()
        with cls._lock:
            if cls._conn.execute("SELECT 1 FROM organizations WHERE org_id=?", (org_id,)).fetchone() is None:
                raise ValueError("organization not found")
            if team_id is not None and cls._conn.execute("SELECT 1 FROM teams WHERE team_id=? AND org_id=?", (team_id, org_id)).fetchone() is None:
                raise ValueError("team not found in organization")
            try:
                cls._conn.execute("INSERT INTO projects(project_id, org_id, team_id, name, slug, created_at) VALUES (?,?,?,?,?,?)", (project_id, org_id, team_id, name, slug, int(time.time())))
                cls._conn.commit()
            except sqlite3.IntegrityError as exc:
                cls._conn.rollback()
                raise ValueError("project slug already exists in organization") from exc

    @classmethod
    def list_projects(cls, org_id: str):
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return cls._conn.execute("SELECT project_id, org_id, team_id, name, slug, created_at FROM projects WHERE org_id=? ORDER BY created_at", (org_id,)).fetchall()

    @classmethod
    def add_membership(cls, user_id: str, org_id: str, role: str = "viewer", team_id: Optional[str] = None, project_id: Optional[str] = None, status: str = "active", invited_by: Optional[str] = None) -> None:
        if role not in {"admin", "editor", "viewer"}:
            raise ValueError("membership role must be admin, editor, or viewer")
        if status not in {"pending", "active", "revoked"}:
            raise ValueError("membership status must be pending, active, or revoked")
        if cls._conn is None:
            cls.init()
        with cls._lock:
            if cls._conn.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone() is None:
                raise ValueError("user not found")
            if cls._conn.execute("SELECT 1 FROM organizations WHERE org_id=?", (org_id,)).fetchone() is None:
                raise ValueError("organization not found")
            if team_id is not None and cls._conn.execute("SELECT 1 FROM teams WHERE team_id=? AND org_id=?", (team_id, org_id)).fetchone() is None:
                raise ValueError("team not found in organization")
            if project_id is not None and cls._conn.execute("SELECT 1 FROM projects WHERE project_id=? AND org_id=?", (project_id, org_id)).fetchone() is None:
                raise ValueError("project not found in organization")
            if project_id is not None:
                project_team = cls._conn.execute("SELECT team_id FROM projects WHERE project_id=? AND org_id=?", (project_id, org_id)).fetchone()[0]
                if team_id is not None and project_team != team_id:
                    raise ValueError("project does not belong to team")
            cls._conn.execute("INSERT OR REPLACE INTO memberships(user_id, org_id, team_id, project_id, role, created_at, status, invited_by) VALUES (?,?,?,?,?,?,?,?)", (user_id, org_id, team_id, project_id, role, int(time.time()), status, invited_by))
            cls._conn.commit()

    @classmethod
    def set_membership_status(cls, user_id: str, org_id: str, status: str, team_id: Optional[str] = None, project_id: Optional[str] = None, expected_status: Optional[str] = None) -> bool:
        if status not in {"pending", "active", "revoked"}:
            raise ValueError("membership status must be pending, active, or revoked")
        if cls._conn is None:
            cls.init()
        with cls._lock:
            status_clause = " AND status=?" if expected_status else ""
            params = [status, user_id, org_id]
            if expected_status:
                params.append(expected_status)
            params.extend([team_id, team_id, project_id, project_id])
            cur = cls._conn.execute(
                "UPDATE memberships SET status=? WHERE user_id=? AND org_id=?" + status_clause + " AND "
                "((team_id IS NULL AND ? IS NULL) OR team_id=?) AND "
                "((project_id IS NULL AND ? IS NULL) OR project_id=?)",
                params,
            )
            cls._conn.commit()
            return cur.rowcount > 0

    @classmethod
    def list_memberships(cls, user_id: Optional[str] = None, org_id: Optional[str] = None):
        if cls._conn is None:
            cls.init()
        query = "SELECT user_id, org_id, team_id, project_id, role, created_at FROM memberships WHERE status='active'"
        params = []
        if user_id is not None:
            query += " AND user_id=?"
            params.append(user_id)
        if org_id is not None:
            query += " AND org_id=?"
            params.append(org_id)
        query += " ORDER BY created_at"
        with cls._lock:
            return cls._conn.execute(query, params).fetchall()

    @classmethod
    def get_run_scope(cls, run_id: str) -> Optional[Dict[str, Any]]:
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().get_run_scope(run_id)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT owner_id, org_id, team_id, project_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return {"owner_id": row[0], "org_id": row[1], "team_id": row[2], "project_id": row[3]} if row else None

    @classmethod
    def get_run_metadata(cls, run_id: str) -> Optional[Dict[str, Any]]:
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().get_run_metadata(run_id)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            row = cls._conn.execute("SELECT config, env, owner_id, org_id, team_id, project_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        try:
            config = json.loads(row[0] or "{}")
        except (TypeError, ValueError):
            config = {}
        try:
            env = json.loads(row[1] or "{}")
        except (TypeError, ValueError):
            env = {}
        return {"run_id": run_id, "config": config, "env": env, "owner_id": row[2], "org_id": row[3], "team_id": row[4], "project_id": row[5]}

    @classmethod
    def user_can_access_scope(cls, user_id: str, org_id: Optional[str], team_id: Optional[str], project_id: Optional[str]) -> bool:
        if not cls.scope_exists(org_id, team_id, project_id):
            return False
        rows = cls.list_memberships(user_id=user_id, org_id=org_id)
        for _, _, member_team, member_project, _role, _created in rows:
            if member_project is None and member_team is None:
                return True
            if project_id is not None and member_project == project_id:
                return True
            if team_id is not None and member_team == team_id and member_project is None:
                return True
        return False

    @classmethod
    def membership_role(cls, user_id: str, org_id: str, team_id: Optional[str] = None, project_id: Optional[str] = None) -> Optional[str]:
        """Return the strongest matching membership role for a valid scope."""
        if not cls.scope_exists(org_id, team_id, project_id):
            return None
        rows = cls.list_memberships(user_id=user_id, org_id=org_id)
        roles = []
        for _, _, member_team, member_project, role, _created in rows:
            matches_org = member_team is None and member_project is None
            matches_team = member_project is None and member_team is not None and member_team == team_id
            matches_project = member_project is not None and member_project == project_id
            if matches_org or matches_team or matches_project:
                roles.append(role)
        for role in ("admin", "editor", "viewer"):
            if role in roles:
                return role
        return None

    @classmethod
    def scope_exists(cls, org_id: Optional[str], team_id: Optional[str], project_id: Optional[str]) -> bool:
        if org_id is None:
            return team_id is None and project_id is None
        if cls._conn is None:
            cls.init()
        with cls._lock:
            if cls._conn.execute("SELECT 1 FROM organizations WHERE org_id=?", (org_id,)).fetchone() is None:
                return False
            if team_id is not None and cls._conn.execute("SELECT 1 FROM teams WHERE team_id=? AND org_id=?", (team_id, org_id)).fetchone() is None:
                return False
            if project_id is not None:
                row = cls._conn.execute("SELECT team_id FROM projects WHERE project_id=? AND org_id=?", (project_id, org_id)).fetchone()
                if row is None or (team_id is not None and row[0] != team_id):
                    return False
        return True

    @classmethod
    def mark_run_status(cls, run_id: str, status: str, reason: Optional[str] = None, failure_context: Optional[Dict[str, Any]] = None) -> None:
        if status not in {"created", "running", "completed", "failed", "cancelled"}:
            raise ValueError(f"invalid run status: {status}")
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().mark_run_status(run_id, status, reason, failure_context)
        cls.flush_pending()
        now = int(time.time())
        with cls._lock:
            cls._conn.execute("UPDATE runs SET status=?, last_heartbeat=?, finished_at=?, failure_context=? WHERE run_id=?", (status, now, now if status in {"completed", "failed", "cancelled"} else None, json.dumps(failure_context or {}, separators=(",", ":")) if failure_context is not None else None, run_id))
            if reason and status == "failed":
                cls._conn.execute("INSERT INTO alerts(run_id, step, epoch, type, message, severity, evidence, confidence, dedupe_key) VALUES (?,?,?,?,?,?,?,?,?)", (run_id, 0, None, "run_failure", reason, "critical", json.dumps(failure_context or {}, separators=(",", ":")), 1.0, "run_failure"))
            cls._conn.commit()
        cls.record_event(run_id, "run_status", step=0, severity="error" if status == "failed" else "info", payload={"status": status, "reason": reason} if reason else {"status": status})
        # Lifecycle transitions are synchronization points: callers may inspect
        # or update the database immediately after this method returns.
        cls.flush_pending()
        cls._safe_notify("run_status", {"run_id": run_id, "status": status})

    @classmethod
    def heartbeat(cls, run_id: str) -> None:
        with cls._lock:
            cls._conn.execute("UPDATE runs SET last_heartbeat=? WHERE run_id=?", (int(time.time()), run_id))
            cls._conn.commit()

    @classmethod
    def recover_incomplete_runs(cls) -> int:
        cutoff = int(time.time()) - max(get_config().crash_timeout_seconds, 1)
        with cls._lock:
            rows = cls._conn.execute("SELECT run_id FROM runs WHERE status IN ('created','running') AND COALESCE(last_heartbeat, started_at, ts) < ?", (cutoff,)).fetchall()
            for (run_id,) in rows:
                cls._conn.execute("UPDATE runs SET status='failed', finished_at=?, last_heartbeat=? WHERE run_id=?", (int(time.time()), int(time.time()), run_id))
                cls._conn.execute("INSERT INTO alerts(run_id, step, epoch, type, message, severity, evidence, confidence, dedupe_key) VALUES (?,?,?,?,?,?,?,?,?)", (run_id, 0, None, "run_failure", "process stopped before the run completed", "critical", None, 1.0, "run_failure"))
            cls._conn.commit()
        return len(rows)

    @classmethod
    def insert_grad_stats_batch(cls, rows: List[Tuple[str, int, Optional[int], str, float, float, float]]):
        if not rows:
            return
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().insert_grad_stats_batch(rows)
        cls._enqueue("grad_stats", rows)

    @classmethod
    def insert_weight_updates_batch(cls, rows: List[Tuple[str, int, Optional[int], str, float]]):
        if not rows:
            return
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().insert_weight_updates_batch(rows)
        cls._enqueue("weight_updates", rows)

    @classmethod
    def insert_alert(cls, run_id: str, step: int, epoch: Optional[int], type_: str, message: str, severity: str, evidence: Optional[Dict[str, Any]] = None, confidence: Optional[float] = None, dedupe_key: Optional[str] = None):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().insert_alert(run_id, step, epoch, type_, message, severity, evidence, confidence, dedupe_key)
        cls._enqueue("alert", (run_id, step, epoch, type_, message, severity, json.dumps(evidence or {}, separators=(",", ":")), confidence, dedupe_key))
        # Alerts are low-volume and user handlers expect them immediately.
        # Telemetry remains asynchronous; only alert durability/notification
        # waits for the current batch.
        cls.flush_pending()
        if severity.lower() in {"critical", "high"}:
            cls.create_or_update_incident(run_id, type_, severity.lower(), step, message)

    @classmethod
    def create_or_update_incident(cls, run_id, fingerprint, severity, step=None, title=None):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().incident_repository.create_or_update(run_id, fingerprint, severity, step, title)
        if cls._conn is None: cls.init()
        now = int(time.time())
        with cls._lock:
            row = cls._conn.execute("SELECT incident_id FROM incidents WHERE run_id=? AND fingerprint=? AND status IN ('open','acknowledged','in_progress')", (run_id, fingerprint)).fetchone()
            if row:
                cls._conn.execute("UPDATE incidents SET last_step=?,alert_count=alert_count+1,updated_at=?,severity=? WHERE incident_id=?", (step,now,severity,row[0]))
                cls._conn.commit()
                return row[0]
            incident_id = "inc_" + uuid.uuid4().hex[:24]
            cls._conn.execute("INSERT INTO incidents(incident_id,run_id,fingerprint,title,status,severity,first_step,last_step,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)", (incident_id,run_id,fingerprint,title or fingerprint,"open",severity,step,step,now,now))
            cls._conn.commit()
            return incident_id

    @classmethod
    def list_incidents(cls, run_id):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().incident_repository.list_for_run(run_id)
        if cls._conn is None: cls.init()
        with cls._lock:
            rows = cls._conn.execute("SELECT incident_id,run_id,fingerprint,title,status,severity,first_step,last_step,alert_count,acknowledged_by,acknowledged_at,resolved_by,resolved_at,resolution,created_at,updated_at FROM incidents WHERE run_id=? ORDER BY updated_at DESC", (run_id,)).fetchall()
        keys = ("incident_id","run_id","fingerprint","title","status","severity","first_step","last_step","alert_count","acknowledged_by","acknowledged_at","resolved_by","resolved_at","resolution","created_at","updated_at")
        return [dict(zip(keys,row)) for row in rows]

    @classmethod
    def list_all_active_incidents(cls):
        cls.init(); rows=cls._conn.execute("SELECT incident_id,run_id,fingerprint,title,status,severity,first_step,last_step,alert_count,acknowledged_by,acknowledged_at,resolved_by,resolved_at,resolution,created_at,updated_at FROM incidents WHERE status IN ('open','acknowledged','in_progress') ORDER BY updated_at").fetchall(); keys=("incident_id","run_id","fingerprint","title","status","severity","first_step","last_step","alert_count","acknowledged_by","acknowledged_at","resolved_by","resolved_at","resolution","created_at","updated_at"); return [dict(zip(keys,row)) for row in rows]

    @classmethod
    def update_incident_status(cls, incident_id, status, actor_id, resolution=None):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().incident_repository.update_status(incident_id, status, actor_id, resolution)
        if cls._conn is None: cls.init()
        now = int(time.time())
        with cls._lock:
            if status == "acknowledged":
                cur = cls._conn.execute("UPDATE incidents SET status=?,acknowledged_by=?,acknowledged_at=?,updated_at=? WHERE incident_id=? AND status='open'", (status,actor_id,now,now,incident_id))
            elif status in {"resolved", "dismissed"}:
                cur = cls._conn.execute("UPDATE incidents SET status=?,resolved_by=?,resolved_at=?,resolution=?,updated_at=? WHERE incident_id=? AND status IN ('open','acknowledged','in_progress')", (status,actor_id,now,resolution,now,incident_id))
            elif status == "in_progress":
                cur = cls._conn.execute("UPDATE incidents SET status=?,updated_at=? WHERE incident_id=? AND status IN ('open','acknowledged')", (status,now,incident_id))
            else:
                raise ValueError("invalid incident status")
            if cur.rowcount:
                cls._conn.execute("INSERT INTO incident_history(incident_id,actor_id,action,metadata,created_at) VALUES (?,?,?,?,?)", (incident_id, actor_id, "status_changed", json.dumps({"status": status, "resolution": resolution}), now))
            cls._conn.commit()
            return cur.rowcount > 0

    @classmethod
    def add_incident_comment(cls, incident_id, actor_id, body):
        cls.init(); comment_id = "com_" + uuid.uuid4().hex[:20]; now = int(time.time())
        cls._conn.execute("INSERT INTO incident_comments(comment_id,incident_id,actor_id,body,created_at) VALUES (?,?,?,?,?)", (comment_id, incident_id, actor_id, body.strip(), now)); cls._conn.commit(); return {"comment_id": comment_id, "incident_id": incident_id, "actor_id": actor_id, "body": body.strip(), "created_at": now}

    @classmethod
    def list_incident_comments(cls, incident_id):
        cls.init(); rows = cls._conn.execute("SELECT comment_id,incident_id,actor_id,body,created_at FROM incident_comments WHERE incident_id=? ORDER BY created_at", (incident_id,)).fetchall(); return [dict(zip(("comment_id","incident_id","actor_id","body","created_at"), r)) for r in rows]

    @classmethod
    def set_incident_assignment(cls, incident_id, owner_id=None, watcher_id=None, actor_id="system"):
        cls.init(); now = int(time.time())
        if owner_id is not None: cls._conn.execute("UPDATE incidents SET acknowledged_by=COALESCE(acknowledged_by,?),updated_at=? WHERE incident_id=?", (owner_id, now, incident_id))
        if watcher_id: cls._conn.execute("INSERT OR IGNORE INTO incident_watchers(incident_id,user_id,created_at) VALUES (?,?,?)", (incident_id, watcher_id, now))
        cls._conn.execute("INSERT INTO incident_history(incident_id,actor_id,action,metadata,created_at) VALUES (?,?,?,?,?)", (incident_id,actor_id,"assignment_changed",json.dumps({"owner_id":owner_id,"watcher_id":watcher_id}),now)); cls._conn.commit()

    @classmethod
    def list_incident_history(cls, incident_id):
        cls.init(); rows=cls._conn.execute("SELECT history_id,incident_id,actor_id,action,metadata,created_at FROM incident_history WHERE incident_id=? ORDER BY created_at",(incident_id,)).fetchall(); return [dict(zip(("history_id","incident_id","actor_id","action","metadata","created_at"),r)) for r in rows]

    @classmethod
    def add_incident_link(cls, incident_id, link_type, link_value):
        cls.init(); cls._conn.execute("INSERT OR IGNORE INTO incident_links(incident_id,link_type,link_value,created_at) VALUES (?,?,?,?)",(incident_id,link_type,link_value,int(time.time()))); cls._conn.commit()

    @classmethod
    def ensure_incident_sla(cls, incident_id, severity, created_at):
        cls.init(); windows={"critical":(900,86400),"high":(1800,172800),"warning":(7200,604800),"info":(86400,1209600)}; ack,res=windows.get(severity,(7200,604800)); now=int(time.time()); cls._conn.execute("INSERT OR IGNORE INTO incident_sla(incident_id,acknowledge_due_at,resolve_due_at,updated_at) VALUES (?,?,?,?)",(incident_id,created_at+ack,created_at+res,now)); cls._conn.commit()

    @classmethod
    def incident_sla(cls, incident_id):
        cls.init(); row=cls._conn.execute("SELECT incident_id,acknowledge_due_at,resolve_due_at,acknowledged_at,resolved_at,breached_at,escalation_level,updated_at FROM incident_sla WHERE incident_id=?",(incident_id,)).fetchone();
        if not row: return None
        data=dict(zip(("incident_id","acknowledge_due_at","resolve_due_at","acknowledged_at","resolved_at","breached_at","escalation_level","updated_at"),row)); now=int(time.time()); data["acknowledgement_breached"]=not data["acknowledged_at"] and now>data["acknowledge_due_at"]; data["resolution_breached"]=not data["resolved_at"] and now>data["resolve_due_at"]; return data

    @classmethod
    def escalate_incident(cls, incident_id):
        cls.init(); now=int(time.time()); cur=cls._conn.execute("UPDATE incident_sla SET breached_at=COALESCE(breached_at,?),escalation_level=escalation_level+1,updated_at=? WHERE incident_id=? AND (breached_at IS NULL OR escalation_level<3)",(now,now,incident_id)); cls._conn.commit(); return cur.rowcount == 1

    @classmethod
    def save_incident_review(cls, incident_id, reviewer_id, impact, root_cause, corrective_actions, followup=None):
        cls.init(); now=int(time.time()); cls._conn.execute("INSERT INTO incident_reviews(incident_id,reviewer_id,impact,root_cause,corrective_actions,followup,completed_at,updated_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(incident_id) DO UPDATE SET reviewer_id=excluded.reviewer_id,impact=excluded.impact,root_cause=excluded.root_cause,corrective_actions=excluded.corrective_actions,followup=excluded.followup,completed_at=excluded.completed_at,updated_at=excluded.updated_at",(incident_id,reviewer_id,impact,root_cause,corrective_actions,followup,now,now)); cls._conn.commit(); return cls.get_incident_review(incident_id)

    @classmethod
    def get_incident_review(cls, incident_id):
        cls.init(); row=cls._conn.execute("SELECT incident_id,reviewer_id,impact,root_cause,corrective_actions,followup,completed_at,updated_at FROM incident_reviews WHERE incident_id=?",(incident_id,)).fetchone(); return dict(zip(("incident_id","reviewer_id","impact","root_cause","corrective_actions","followup","completed_at","updated_at"),row)) if row else None

    @classmethod
    def create_integration(cls, integration_id, organization_id, provider, endpoint, event_types=None):
        cls.init(); cls._conn.execute("INSERT INTO integrations(integration_id,organization_id,provider,endpoint,event_types,created_at) VALUES (?,?,?,?,?,?)",(integration_id,organization_id,provider,endpoint,json.dumps(event_types or []),int(time.time()))); cls._conn.commit()
    @classmethod
    def list_integrations(cls, organization_id=None, enabled=True):
        cls.init(); q="SELECT integration_id,organization_id,provider,endpoint,enabled,event_types,created_at FROM integrations WHERE enabled=?"; p=[1 if enabled else 0]
        if organization_id is not None:q+=" AND organization_id=?";p.append(organization_id)
        rows=cls._conn.execute(q,p).fetchall(); return [dict(zip(("integration_id","organization_id","provider","endpoint","enabled","event_types","created_at"),r)) for r in rows]
    @classmethod
    def enqueue_integration_event(cls,event_id,event_type,organization_id,incident_id,run_id,payload):
        cls.init(); cls._conn.execute("INSERT OR IGNORE INTO integration_outbox(event_id,event_type,organization_id,incident_id,run_id,payload,created_at) VALUES (?,?,?,?,?,?,?)",(event_id,event_type,organization_id,incident_id,run_id,json.dumps(payload,separators=(",",":")),int(time.time())));cls._conn.commit();return event_id
    @classmethod
    def list_pending_integration_events(cls,limit=25):
        cls.init(); rows=cls._conn.execute("SELECT event_id,event_type,organization_id,incident_id,run_id,payload,attempts FROM integration_outbox WHERE status='pending' AND attempts<8 ORDER BY created_at LIMIT ?",(limit,)).fetchall(); return [dict(zip(("event_id","event_type","organization_id","incident_id","run_id","payload","attempts"),r)) for r in rows]
    @classmethod
    def mark_integration_delivered(cls,event_id): cls._conn.execute("UPDATE integration_outbox SET status='delivered',delivered_at=? WHERE event_id=?",(int(time.time()),event_id));cls._conn.commit()
    @classmethod
    def mark_integration_failed(cls,event_id,error): cls._conn.execute("UPDATE integration_outbox SET attempts=attempts+1,last_error=? WHERE event_id=?",(error[:2000],event_id));cls._conn.commit()

    @classmethod
    def get_security_policy(cls, organization_id):
        cls.init(); row=cls._conn.execute("SELECT organization_id,retention_days,encryption_mode,allowed_ips,updated_by,updated_at FROM security_policies WHERE organization_id=?",(organization_id,)).fetchone();
        return dict(zip(("organization_id","retention_days","encryption_mode","allowed_ips","updated_by","updated_at"),row)) if row else {"organization_id":organization_id,"retention_days":365,"encryption_mode":"managed","allowed_ips":"[]"}

    @classmethod
    def set_security_policy(cls, organization_id, retention_days, encryption_mode, allowed_ips, actor_id):
        cls.init(); now=int(time.time()); cls._conn.execute("INSERT INTO security_policies(organization_id,retention_days,encryption_mode,allowed_ips,updated_by,updated_at) VALUES (?,?,?,?,?,?) ON CONFLICT(organization_id) DO UPDATE SET retention_days=excluded.retention_days,encryption_mode=excluded.encryption_mode,allowed_ips=excluded.allowed_ips,updated_by=excluded.updated_by,updated_at=excluded.updated_at",(organization_id,retention_days,encryption_mode,json.dumps(allowed_ips),actor_id,now)); cls._conn.commit(); return cls.get_security_policy(organization_id)

    @classmethod
    def create_session(cls, session_id, token_hash, user_id, ip_address, user_agent, expires_at):
        cls.init(); now=int(time.time()); cls._conn.execute("INSERT INTO sessions(session_id,user_id,token_hash,ip_address,user_agent,created_at,expires_at,revoked_at) VALUES (?,?,?,?,?,?,?,NULL)",(session_id,user_id,token_hash,ip_address,user_agent,now,expires_at)); cls._conn.commit()

    @classmethod
    def list_sessions(cls, user_id=None):
        cls.init(); q="SELECT session_id,user_id,ip_address,user_agent,created_at,expires_at,revoked_at FROM sessions"; p=[]
        if user_id: q += " WHERE user_id=?"; p.append(user_id)
        rows=cls._conn.execute(q+" ORDER BY created_at DESC",p).fetchall(); return [dict(zip(("session_id","user_id","ip_address","user_agent","created_at","expires_at","revoked_at"),r)) for r in rows]

    @classmethod
    def revoke_session(cls, session_id):
        cls.init(); cur=cls._conn.execute("UPDATE sessions SET revoked_at=? WHERE session_id=? AND revoked_at IS NULL",(int(time.time()),session_id)); cls._conn.commit(); return cur.rowcount == 1

    @classmethod
    def revoke_sessions_for_user(cls, user_id):
        cls.init(); cls._conn.execute("UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",(int(time.time()),user_id)); cls._conn.commit()

    @classmethod
    def record_event(cls, run_id: str, event_type: str, step: Optional[int] = None, epoch: Optional[int] = None, severity: str = "info", message: Optional[str] = None, payload: Optional[Dict[str, Any]] = None) -> None:
        """Best-effort durable diagnostic event; never disrupts training."""
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            try:
                from .repositories import get_telemetry_repository
                return get_telemetry_repository().record_event(run_id, event_type, step, epoch, severity, message, payload)
            except Exception:
                logger.exception("Unable to record PostgreSQL GradScope event: %s", event_type)
                return
        try:
            cls._enqueue("timeline", (run_id, time.time_ns(), step, epoch, event_type, severity, message, json.dumps(payload or {}, separators=(",", ":"))))
        except Exception:
            logger.exception("Unable to record GradScope event: %s", event_type)

    @classmethod
    def fetch_events(cls, run_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().fetch_events(run_id, limit)
        if cls._conn is None:
            cls.init()
        cls.flush_pending()
        with cls._lock:
            rows = cls._conn.execute("SELECT id, ts_ns, step, epoch, event_type, severity, message, payload FROM run_events WHERE run_id=? ORDER BY id ASC LIMIT ?", (run_id, limit)).fetchall()
        events = []
        for i, ts, step, epoch, typ, sev, msg, payload in rows:
            try:
                payload_obj = json.loads(payload or "{}")
            except (TypeError, ValueError):
                logger.warning("Invalid timeline payload for run %s event %s", run_id, i)
                payload_obj = {"_invalid_payload": True}
            events.append({"id": i, "ts_ns": ts, "step": step, "epoch": epoch, "event_type": typ, "severity": sev, "message": msg, "payload": payload_obj})
        return events

    @classmethod
    def list_issues_for_user(cls, user_id: str, limit: int = 100):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_issue_repository
            return get_issue_repository().list_issues_for_user(user_id, limit)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            rows = cls._conn.execute(
                "SELECT DISTINCT i.issue_id, i.fingerprint, i.title, i.owner_id, i.org_id, i.team_id, i.project_id, "
                "i.first_seen, i.last_seen, i.occurrence_count, i.status, i.dimensions "
                "FROM issue_groups i JOIN run_issues ri ON ri.issue_id=i.issue_id JOIN runs r ON r.run_id=ri.run_id "
                "WHERE r.owner_id=? OR EXISTS (SELECT 1 FROM memberships m WHERE m.user_id=? AND m.status='active' "
                "AND m.org_id=r.org_id AND (m.team_id IS NULL AND m.project_id IS NULL OR m.project_id=r.project_id "
                "OR m.team_id=r.team_id AND m.project_id IS NULL)) ORDER BY i.last_seen DESC LIMIT ?",
                (user_id, user_id, max(1, min(limit, 1000))),
            ).fetchall()
        return cls._issue_rows_to_dicts(rows)

    @staticmethod
    def _issue_rows_to_dicts(rows):
        result = []
        for issue_id, fingerprint, title, owner, org, team, project, first, last, count, status, dimensions in rows:
            try:
                dimensions = json.loads(dimensions or "{}")
            except (TypeError, ValueError):
                dimensions = {}
            result.append({"issue_id": issue_id, "fingerprint": fingerprint, "title": title, "owner_id": owner,
                           "org_id": org, "team_id": team, "project_id": project, "first_seen": first,
                           "last_seen": last, "occurrence_count": count, "status": status, "dimensions": dimensions})
        return result

    @classmethod
    def issue_runs_for_user(cls, issue_id: str, user_id: str):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_issue_repository
            return get_issue_repository().issue_runs_for_user(issue_id, user_id)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return [{"run_id": r, "step": s, "created_at": c} for r, s, c in cls._conn.execute(
                "SELECT ri.run_id, ri.step, ri.created_at FROM run_issues ri JOIN runs r ON r.run_id=ri.run_id "
                "WHERE ri.issue_id=? AND (r.owner_id=? OR EXISTS (SELECT 1 FROM memberships m WHERE m.user_id=? "
                "AND m.status='active' AND m.org_id=r.org_id AND (m.team_id IS NULL AND m.project_id IS NULL "
                "OR m.project_id=r.project_id OR m.team_id=r.team_id AND m.project_id IS NULL))) ORDER BY ri.created_at DESC",
                (issue_id, user_id, user_id),
            ).fetchall()]

    @classmethod
    def health(cls) -> Dict[str, Any]:
        queue_depth = cls._write_queue.qsize() if cls._write_queue is not None else None
        writer_alive = bool(cls._writer_thread and cls._writer_thread.is_alive())
        db_ok = False
        error = None
        try:
            if cls._conn is None:
                cls.init()
            with cls._lock:
                cls._conn.execute("SELECT 1").fetchone()
            db_ok = True
        except Exception as exc:
            error = repr(exc)
        ready = db_ok and writer_alive and cls._writer_error is None
        return {"status": "ok" if ready else "degraded", "ready": ready, "database": db_ok, "writer_alive": writer_alive, "writer_error": repr(cls._writer_error) if cls._writer_error else error, "queue_depth": queue_depth}

    @classmethod
    def metrics(cls) -> Dict[str, Any]:
        health = cls.health()
        health.update({"write_batches": cls._write_batches, "write_events": cls._write_events, "write_failures": cls._write_failures, "dropped_events": cls._dropped_events, "last_write_latency_ms": cls._last_write_latency_ms, "last_write_at": cls._last_write_at})
        return health

    @classmethod
    def fetch_alerts(cls, run_id: str) -> List[Dict[str, Any]]:
        import json
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().fetch_alerts(run_id)
        if cls._conn is None:
            cls.init()
        cls.flush_pending()
        
        cursor = cls._conn.execute(
            "SELECT step, epoch, type, message, severity, evidence, confidence, dedupe_key FROM alerts WHERE run_id=? ORDER BY step ASC",
            (run_id,)
        )
        return [
            {
                "step": step,
                "epoch": epoch,
                "type": type_,
                "message": msg,
                "severity": sev,
                "evidence": json.loads(evidence or "{}"),
                "confidence": confidence,
                "dedupe_key": dedupe_key,
            }
            for step, epoch, type_, msg, sev, evidence, confidence, dedupe_key in cursor.fetchall()
        ]

    @classmethod
    def upsert_issue(cls, run_id: str, fingerprint: str, title: str, dimensions: Dict[str, Any], step: Optional[int] = None) -> Optional[str]:
        """Persist a tenant-scoped issue occurrence without affecting training."""
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_issue_repository
            return get_issue_repository().upsert_issue(run_id, fingerprint, title, dimensions, step)
        import hashlib
        if cls._conn is None:
            cls.init()
        with cls._lock:
            run = cls._conn.execute("SELECT owner_id, org_id, team_id, project_id FROM runs WHERE run_id=?", (run_id,)).fetchone()
            if run is None:
                return None
            now = int(time.time())
            issue_id = "iss_" + hashlib.sha256(f"{fingerprint}:{run[1]}:{run[3]}".encode()).hexdigest()[:24]
            existing = cls._conn.execute("SELECT issue_id FROM issue_groups WHERE fingerprint=?", (fingerprint,)).fetchone()
            if existing is None:
                cls._conn.execute("INSERT INTO issue_groups(issue_id, fingerprint, title, owner_id, org_id, team_id, project_id, first_seen, last_seen, occurrence_count, dimensions) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (issue_id, fingerprint, title[:500], run[0], run[1], run[2], run[3], now, now, 0, json.dumps(dimensions or {}, separators=(",", ":"))))
            row = cls._conn.execute("SELECT issue_id FROM issue_groups WHERE fingerprint=?", (fingerprint,)).fetchone()
            issue_id = row[0]
            inserted = cls._conn.execute("INSERT OR IGNORE INTO run_issues(run_id, issue_id, step, created_at) VALUES (?,?,?,?)", (run_id, issue_id, step if step is not None else -1, now)).rowcount
            if inserted:
                cls._conn.execute("UPDATE issue_groups SET last_seen=?, occurrence_count=occurrence_count+1, title=? WHERE issue_id=?", (now, title[:500], issue_id))
            cls._conn.commit()
            return issue_id

    @classmethod
    def list_issues(cls, limit: int = 100):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_issue_repository
            return get_issue_repository().list_issues(limit)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            rows = cls._conn.execute("SELECT issue_id, fingerprint, title, owner_id, org_id, team_id, project_id, first_seen, last_seen, occurrence_count, status, dimensions FROM issue_groups ORDER BY last_seen DESC LIMIT ?", (max(1, min(limit, 1000)),)).fetchall()
        result = []
        for issue_id, fingerprint, title, owner, org, team, project, first, last, count, status, dimensions in rows:
            try:
                dimensions = json.loads(dimensions or "{}")
            except (TypeError, ValueError):
                dimensions = {}
            result.append({"issue_id": issue_id, "fingerprint": fingerprint, "title": title, "owner_id": owner, "org_id": org, "team_id": team, "project_id": project, "first_seen": first, "last_seen": last, "occurrence_count": count, "status": status, "dimensions": dimensions})
        return result

    @classmethod
    def issue_runs(cls, issue_id: str):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_issue_repository
            return get_issue_repository().issue_runs(issue_id)
        if cls._conn is None:
            cls.init()
        with cls._lock:
            return [{"run_id": r, "step": s, "created_at": c} for r, s, c in cls._conn.execute("SELECT run_id, step, created_at FROM run_issues WHERE issue_id=? ORDER BY created_at DESC", (issue_id,)).fetchall()]

    @classmethod
    def insert_drift_batch(cls, rows: List[Tuple[str, int, str, float]]):

        if not rows:
            return
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().insert_drift_batch(rows)
        cls._enqueue("drift", rows)

    @classmethod
    def fetch_grad_stats(cls, run_id: str, epoch: int):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().fetch_grad_stats(run_id, epoch)
        cls.flush_pending()
        with cls._lock:
            cur = cls._conn.execute(
                "SELECT name, norm, mean, max FROM grad_stats WHERE run_id=? AND epoch=?",
                (run_id, epoch),
            )
            return cur.fetchall()

    @classmethod
    def insert_metric(cls, run_id: str, step: int, epoch: Optional[int], name: str, value: float):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().insert_metric(run_id, step, epoch, name, value)
        cls._enqueue("metric", (run_id, step, epoch, name, value))

    @classmethod
    def fetch_metrics(cls, run_id: str, name: str, limit: int = 100):
        if os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
            from .repositories import get_telemetry_repository
            return get_telemetry_repository().fetch_metrics(run_id, name, limit)
        cls.flush_pending()
        with cls._lock:
            cur = cls._conn.execute(
                "SELECT step, epoch, value FROM metrics WHERE run_id=? AND name=? ORDER BY step DESC LIMIT ?",
                (run_id, name, limit),
            )
            return cur.fetchall()

    @classmethod
    def register_listener(cls, fn: Callable[[str, Dict], None]):
        if fn not in cls._listeners:
            cls._listeners.append(fn)

    @classmethod
    def unregister_listener(cls, fn: Callable[[str, Dict], None]):
        try:
            cls._listeners.remove(fn)
        except ValueError:
            pass

    @classmethod
    def close(cls):
        cls.flush_pending()
        cls._stop_writer()
        with cls._lock:
            if cls._conn is not None:
                cls._conn.commit()
                cls._conn.close()
                cls._conn = None

    @classmethod
    def _notify(cls, event: str, payload: Dict):
        for fn in list(cls._listeners):
            try:
                fn(event, payload)
            except Exception:
                logger.exception("GradScope listener failed for event %s", event)
