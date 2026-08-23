"""Database boundary used by workers and future repository migrations.

Application code should obtain a backend through this module instead of
constructing connections directly. The legacy Storage facade remains available
for backwards compatibility during the repository migration.
"""
from __future__ import annotations
import os

def backend_name() -> str:
    return os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()

def is_postgres() -> bool:
    return backend_name() == "postgres"

def database_for_repository():
    if not is_postgres(): return None
    dsn=os.environ.get("GRADSCOPE_POSTGRES_DSN")
    if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required for PostgreSQL")
    from .postgres import PostgresDatabase
    return PostgresDatabase(dsn)

def close_cached_databases():
    from .repositories.factory import get_run_repository, get_identity_repository, get_tenant_repository, get_telemetry_repository
    for factory in (get_run_repository,get_identity_repository,get_tenant_repository,get_telemetry_repository):
        try:
            repo=factory(); db=getattr(repo,"database",None)
            if db: db.close()
        except Exception:
            pass
