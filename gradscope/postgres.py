"""Optional PostgreSQL connection pool and migration runner.

This module is deliberately independent from the SQLite Storage class. The
application can adopt these repositories incrementally without changing local
development defaults.
"""
from contextlib import contextmanager
from typing import Iterator, Optional


MIGRATIONS = [
    (1, """
    CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now());
    CREATE TABLE IF NOT EXISTS users (user_id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, role TEXT NOT NULL, api_key_hash TEXT NOT NULL, created_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS organizations (org_id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT UNIQUE NOT NULL, created_at BIGINT NOT NULL, owner_id TEXT REFERENCES users(user_id), status TEXT NOT NULL DEFAULT 'active');
    CREATE TABLE IF NOT EXISTS api_keys (key_id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(user_id) ON DELETE CASCADE, name TEXT NOT NULL, key_type TEXT NOT NULL, key_hash TEXT NOT NULL, scopes JSONB NOT NULL DEFAULT '[]'::jsonb, organization_id TEXT REFERENCES organizations(org_id) ON DELETE CASCADE, created_at BIGINT NOT NULL, last_used_at BIGINT, expires_at BIGINT, revoked_at BIGINT, created_by TEXT, allowed_ips TEXT);
    CREATE INDEX IF NOT EXISTS idx_pg_api_keys_owner ON api_keys(owner_id);
    CREATE TABLE IF NOT EXISTS service_accounts (service_id TEXT PRIMARY KEY, name TEXT NOT NULL, key_hash TEXT NOT NULL, scopes JSONB NOT NULL DEFAULT '[]'::jsonb, org_id TEXT REFERENCES organizations(org_id) ON DELETE CASCADE, created_at BIGINT NOT NULL, expires_at BIGINT, revoked_at BIGINT);
    CREATE TABLE IF NOT EXISTS teams (team_id TEXT PRIMARY KEY, org_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, name TEXT NOT NULL, slug TEXT NOT NULL, created_at BIGINT NOT NULL, UNIQUE(org_id, slug));
    CREATE TABLE IF NOT EXISTS projects (project_id TEXT PRIMARY KEY, org_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, team_id TEXT REFERENCES teams(team_id) ON DELETE SET NULL, name TEXT NOT NULL, slug TEXT NOT NULL, created_at BIGINT NOT NULL, UNIQUE(org_id, slug));
    CREATE TABLE IF NOT EXISTS memberships (membership_id BIGSERIAL PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE, org_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, team_id TEXT REFERENCES teams(team_id) ON DELETE CASCADE, project_id TEXT REFERENCES projects(project_id) ON DELETE CASCADE, role TEXT NOT NULL, created_at BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'active', invited_by TEXT);
    CREATE UNIQUE INDEX IF NOT EXISTS uq_pg_membership_scope ON memberships(user_id, org_id, COALESCE(team_id, ''), COALESCE(project_id, ''));
    CREATE TABLE IF NOT EXISTS invitations (invitation_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, email TEXT NOT NULL, role TEXT NOT NULL, team_id TEXT REFERENCES teams(team_id) ON DELETE CASCADE, project_id TEXT REFERENCES projects(project_id) ON DELETE CASCADE, token_hash TEXT UNIQUE NOT NULL, expires_at BIGINT NOT NULL, accepted_at BIGINT, revoked_at BIGINT, invited_by TEXT REFERENCES users(user_id), created_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, ts BIGINT, framework TEXT, config JSONB NOT NULL DEFAULT '{}'::jsonb, env JSONB NOT NULL DEFAULT '{}'::jsonb, owner_id TEXT REFERENCES users(user_id), org_id TEXT REFERENCES organizations(org_id) ON DELETE SET NULL, team_id TEXT REFERENCES teams(team_id) ON DELETE SET NULL, project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL, status TEXT);
    CREATE TABLE IF NOT EXISTS audit_events (event_id BIGSERIAL PRIMARY KEY, actor_id TEXT NOT NULL, action TEXT NOT NULL, resource_type TEXT, resource_id TEXT, organization_id TEXT, metadata JSONB NOT NULL DEFAULT '{}'::jsonb, ip_address INET, user_agent TEXT, created_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS grad_stats (run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, step BIGINT NOT NULL, epoch BIGINT, name TEXT NOT NULL, norm DOUBLE PRECISION, mean DOUBLE PRECISION, max DOUBLE PRECISION);
    CREATE TABLE IF NOT EXISTS weight_updates (run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, step BIGINT NOT NULL, epoch BIGINT, name TEXT NOT NULL, update_norm DOUBLE PRECISION);
    CREATE TABLE IF NOT EXISTS metrics (run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, step BIGINT NOT NULL, epoch BIGINT, name TEXT NOT NULL, value DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS drift (run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, epoch BIGINT NOT NULL, name TEXT NOT NULL, drift_norm DOUBLE PRECISION NOT NULL);
    CREATE TABLE IF NOT EXISTS run_events (id BIGSERIAL PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, ts_ns BIGINT NOT NULL, step BIGINT, epoch BIGINT, event_type TEXT NOT NULL, severity TEXT NOT NULL, message TEXT, payload JSONB NOT NULL DEFAULT '{}'::jsonb);
    CREATE TABLE IF NOT EXISTS alerts (id BIGSERIAL PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, step BIGINT NOT NULL, epoch BIGINT, type TEXT NOT NULL, message TEXT NOT NULL, severity TEXT NOT NULL, evidence JSONB NOT NULL DEFAULT '{}'::jsonb, confidence DOUBLE PRECISION, dedupe_key TEXT);
    CREATE TABLE IF NOT EXISTS issue_groups (issue_id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, title TEXT NOT NULL, owner_id TEXT, org_id TEXT REFERENCES organizations(org_id) ON DELETE SET NULL, team_id TEXT REFERENCES teams(team_id) ON DELETE SET NULL, project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL, first_seen BIGINT NOT NULL, last_seen BIGINT NOT NULL, occurrence_count BIGINT NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', dimensions JSONB NOT NULL DEFAULT '{}'::jsonb);
    CREATE TABLE IF NOT EXISTS run_issues (run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE, issue_id TEXT NOT NULL REFERENCES issue_groups(issue_id) ON DELETE CASCADE, step BIGINT, created_at BIGINT NOT NULL, PRIMARY KEY(run_id, issue_id, step));
    CREATE INDEX IF NOT EXISTS idx_pg_issue_org_seen ON issue_groups(org_id, last_seen DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_run_issues_issue ON run_issues(issue_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_metrics_run_name_step ON metrics(run_id, name, step DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_grad_run_epoch ON grad_stats(run_id, epoch);
    CREATE INDEX IF NOT EXISTS idx_pg_events_run_id ON run_events(run_id, id);
    CREATE INDEX IF NOT EXISTS idx_pg_alerts_run_step ON alerts(run_id, step);
    CREATE INDEX IF NOT EXISTS idx_pg_runs_owner ON runs(owner_id);
    CREATE INDEX IF NOT EXISTS idx_pg_runs_scope ON runs(org_id, team_id, project_id);
    CREATE INDEX IF NOT EXISTS idx_pg_memberships_user ON memberships(user_id, org_id, status);
    CREATE INDEX IF NOT EXISTS idx_pg_memberships_org ON memberships(org_id, status);
    CREATE INDEX IF NOT EXISTS idx_pg_audit_actor ON audit_events(actor_id, created_at);
    """),
    (2, """
    CREATE TABLE IF NOT EXISTS incidents (
      incident_id TEXT PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
      fingerprint TEXT NOT NULL,
      title TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','acknowledged','in_progress','resolved','dismissed')),
      severity TEXT NOT NULL,
      first_step BIGINT,
      last_step BIGINT,
      alert_count BIGINT NOT NULL DEFAULT 1,
      acknowledged_by TEXT,
      acknowledged_at BIGINT,
      resolved_by TEXT,
      resolved_at BIGINT,
      resolution TEXT,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS uq_pg_active_incident ON incidents(run_id, fingerprint) WHERE status IN ('open','acknowledged','in_progress');
    CREATE INDEX IF NOT EXISTS idx_pg_incidents_run_updated ON incidents(run_id, updated_at DESC);
    """),
    (3, """
    CREATE TABLE IF NOT EXISTS security_policies (organization_id TEXT PRIMARY KEY REFERENCES organizations(org_id) ON DELETE CASCADE, retention_days BIGINT NOT NULL DEFAULT 365, encryption_mode TEXT NOT NULL DEFAULT 'managed', allowed_ips JSONB NOT NULL DEFAULT '[]'::jsonb, updated_by TEXT, updated_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions (session_id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE, token_hash TEXT UNIQUE NOT NULL, ip_address INET, user_agent TEXT, created_at BIGINT NOT NULL, expires_at BIGINT NOT NULL, revoked_at BIGINT);
    CREATE TABLE IF NOT EXISTS incident_history (history_id BIGSERIAL PRIMARY KEY, incident_id TEXT NOT NULL REFERENCES incidents(incident_id) ON DELETE CASCADE, actor_id TEXT NOT NULL, action TEXT NOT NULL, metadata JSONB NOT NULL DEFAULT '{}'::jsonb, created_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS incident_comments (comment_id TEXT PRIMARY KEY, incident_id TEXT NOT NULL REFERENCES incidents(incident_id) ON DELETE CASCADE, actor_id TEXT NOT NULL, body TEXT NOT NULL, created_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS incident_watchers (incident_id TEXT NOT NULL REFERENCES incidents(incident_id) ON DELETE CASCADE, user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE, created_at BIGINT NOT NULL, PRIMARY KEY(incident_id,user_id));
    CREATE TABLE IF NOT EXISTS incident_links (incident_id TEXT NOT NULL REFERENCES incidents(incident_id) ON DELETE CASCADE, link_type TEXT NOT NULL, link_value TEXT NOT NULL, created_at BIGINT NOT NULL, PRIMARY KEY(incident_id,link_type,link_value));
    CREATE INDEX IF NOT EXISTS idx_pg_sessions_user ON sessions(user_id, revoked_at, expires_at);
    CREATE INDEX IF NOT EXISTS idx_pg_incident_history ON incident_history(incident_id, created_at);
    """),
    (4, """
    CREATE TABLE IF NOT EXISTS incident_sla (incident_id TEXT PRIMARY KEY REFERENCES incidents(incident_id) ON DELETE CASCADE, acknowledge_due_at BIGINT NOT NULL, resolve_due_at BIGINT NOT NULL, acknowledged_at BIGINT, resolved_at BIGINT, breached_at BIGINT, escalation_level BIGINT NOT NULL DEFAULT 0, updated_at BIGINT NOT NULL);
    CREATE TABLE IF NOT EXISTS incident_reviews (incident_id TEXT PRIMARY KEY REFERENCES incidents(incident_id) ON DELETE CASCADE, reviewer_id TEXT NOT NULL, impact TEXT NOT NULL, root_cause TEXT NOT NULL, corrective_actions TEXT NOT NULL, followup TEXT, completed_at BIGINT NOT NULL, updated_at BIGINT NOT NULL);
    """),
    (5, """
    CREATE TABLE IF NOT EXISTS event_projects (project_key_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, name TEXT NOT NULL, secret_hash TEXT NOT NULL, created_at BIGINT NOT NULL, revoked_at BIGINT);
    CREATE TABLE IF NOT EXISTS events (event_id TEXT PRIMARY KEY, project_key_id TEXT NOT NULL REFERENCES event_projects(project_key_id) ON DELETE CASCADE, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, timestamp DOUBLE PRECISION NOT NULL, event_type TEXT NOT NULL, environment TEXT, release TEXT, fingerprint TEXT, trace_id TEXT, span_id TEXT, run_id TEXT REFERENCES runs(run_id) ON DELETE SET NULL, dataset_version TEXT, payload JSONB NOT NULL DEFAULT '{}'::jsonb, created_at BIGINT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_pg_events_scope_time ON events(organization_id, project_id, timestamp DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_events_fingerprint ON events(project_id, fingerprint, timestamp DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_events_trace ON events(trace_id, timestamp DESC);
    """),
    (6, """
    CREATE TABLE IF NOT EXISTS releases (release_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, name TEXT NOT NULL, commit_sha TEXT, repository TEXT, branch TEXT, dataset_version TEXT, environment TEXT, created_at BIGINT NOT NULL, first_seen BIGINT, last_seen BIGINT);
    CREATE TABLE IF NOT EXISTS deployments (deployment_id TEXT PRIMARY KEY, release_id TEXT NOT NULL REFERENCES releases(release_id) ON DELETE CASCADE, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, environment TEXT NOT NULL, status TEXT NOT NULL, deployed_by TEXT, started_at BIGINT NOT NULL, completed_at BIGINT, metadata JSONB NOT NULL DEFAULT '{}'::jsonb);
    CREATE TABLE IF NOT EXISTS traces (trace_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, run_id TEXT REFERENCES runs(run_id) ON DELETE SET NULL, environment TEXT, release TEXT, sampled BOOLEAN NOT NULL DEFAULT TRUE, start_time DOUBLE PRECISION NOT NULL, end_time DOUBLE PRECISION);
    CREATE TABLE IF NOT EXISTS spans (span_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL REFERENCES traces(trace_id) ON DELETE CASCADE, parent_span_id TEXT, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, name TEXT NOT NULL, kind TEXT, status TEXT, start_time DOUBLE PRECISION NOT NULL, end_time DOUBLE PRECISION, attributes JSONB NOT NULL DEFAULT '{}'::jsonb);
    CREATE INDEX IF NOT EXISTS idx_pg_releases_project_time ON releases(project_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_deployments_project_time ON deployments(project_id, started_at DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_spans_trace_time ON spans(trace_id, start_time);
    """),
    (7, """
    CREATE TABLE IF NOT EXISTS datasets (dataset_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(org_id) ON DELETE CASCADE, project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE, name TEXT NOT NULL, description TEXT, created_by TEXT NOT NULL, created_at BIGINT NOT NULL, archived_at BIGINT);
    CREATE UNIQUE INDEX IF NOT EXISTS uq_pg_datasets_scope_name ON datasets(organization_id, project_id, name);
    CREATE TABLE IF NOT EXISTS dataset_commits (commit_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE, parent_commit_id TEXT, manifest_hash TEXT NOT NULL, status TEXT NOT NULL, source_uri TEXT, message TEXT, created_by TEXT NOT NULL, created_at BIGINT NOT NULL, completed_at BIGINT, error TEXT, run_id TEXT REFERENCES runs(run_id) ON DELETE SET NULL);
    CREATE TABLE IF NOT EXISTS dataset_files (commit_id TEXT NOT NULL REFERENCES dataset_commits(commit_id) ON DELETE CASCADE, path TEXT NOT NULL, uri TEXT, checksum TEXT, size_bytes BIGINT, row_count BIGINT, schema_hash TEXT, metadata JSONB NOT NULL DEFAULT '{}'::jsonb, PRIMARY KEY(commit_id,path));
    CREATE TABLE IF NOT EXISTS dataset_refs (dataset_id TEXT NOT NULL REFERENCES datasets(dataset_id) ON DELETE CASCADE, ref_name TEXT NOT NULL, commit_id TEXT NOT NULL REFERENCES dataset_commits(commit_id) ON DELETE RESTRICT, ref_type TEXT NOT NULL, created_by TEXT NOT NULL, updated_at BIGINT NOT NULL, PRIMARY KEY(dataset_id,ref_name));
    CREATE TABLE IF NOT EXISTS dataset_statistics (commit_id TEXT NOT NULL REFERENCES dataset_commits(commit_id) ON DELETE CASCADE, column_name TEXT NOT NULL, data_type TEXT, null_count BIGINT, distinct_count BIGINT, min_value DOUBLE PRECISION, max_value DOUBLE PRECISION, mean_value DOUBLE PRECISION, stddev DOUBLE PRECISION, distribution JSONB, computed_at BIGINT NOT NULL, PRIMARY KEY(commit_id,column_name));
    CREATE TABLE IF NOT EXISTS dataset_lineage (commit_id TEXT NOT NULL REFERENCES dataset_commits(commit_id) ON DELETE CASCADE, run_id TEXT REFERENCES runs(run_id) ON DELETE CASCADE, release_id TEXT, issue_id TEXT, incident_id TEXT, relation_type TEXT NOT NULL, created_at BIGINT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_pg_dataset_commits_dataset ON dataset_commits(dataset_id, created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_pg_dataset_lineage_commit ON dataset_lineage(commit_id, created_at DESC);
    """),
]


class PostgresUnavailable(RuntimeError):
    pass


class PostgresDatabase:
    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 10):
        try:
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise PostgresUnavailable("Install gradscope[postgres] to use PostgreSQL") from exc
        self.pool = ConnectionPool(conninfo=dsn, min_size=min_size, max_size=max_size, open=True)

    @contextmanager
    def connection(self) -> Iterator[object]:
        with self.pool.connection() as conn:
            yield conn

    @contextmanager
    def transaction(self) -> Iterator[object]:
        with self.pool.connection() as conn:
            with conn.transaction():
                yield conn

    def migrate(self) -> None:
        with self.transaction() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            for version, sql in MIGRATIONS:
                if conn.execute("SELECT 1 FROM schema_migrations WHERE version=%s", (version,)).fetchone():
                    continue
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (version,))

    def health(self) -> dict:
        try:
            with self.connection() as conn:
                conn.execute("SELECT 1").fetchone()
            return {"ready": True, "backend": "postgres"}
        except Exception as exc:
            return {"ready": False, "backend": "postgres", "error": repr(exc)}

    def close(self) -> None:
        self.pool.close()
