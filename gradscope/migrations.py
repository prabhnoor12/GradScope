"""Migration ownership and operational helpers.

PostgreSQL migrations live in ``gradscope.postgres.MIGRATIONS`` and are applied
transactionally by ``PostgresDatabase``. SQLite schema compatibility remains in
the legacy facade until its repository extraction is complete.
"""
from .postgres import MIGRATIONS

CURRENT_POSTGRES_VERSION = max(version for version, _ in MIGRATIONS)

def postgres_migration_status(database):
    with database.connection() as conn:
        rows=conn.execute("SELECT version,applied_at FROM schema_migrations ORDER BY version").fetchall()
    return {"current": rows[-1][0] if rows else 0, "target": CURRENT_POSTGRES_VERSION, "applied": [{"version":r[0],"applied_at":r[1]} for r in rows]}
