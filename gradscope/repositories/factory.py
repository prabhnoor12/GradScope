from __future__ import annotations

import os
from functools import lru_cache

from .sqlite import SQLiteRunRepository
from .identity import SQLiteIdentityRepository
from .tenant import SQLiteTenantRepository
from .telemetry import SQLiteTelemetryRepository
from .issues import SQLiteIssueRepository


@lru_cache(maxsize=1)
def get_run_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite":
        return SQLiteRunRepository()
    if backend == "postgres":
        dsn = os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when GRADSCOPE_DB_BACKEND=postgres")
        from .postgres import PostgresRunRepository
        from ..postgres import PostgresDatabase
        return PostgresRunRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")


@lru_cache(maxsize=1)
def get_identity_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite":
        return SQLiteIdentityRepository()
    if backend == "postgres":
        dsn = os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn:
            raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when GRADSCOPE_DB_BACKEND=postgres")
        from .identity import PostgresIdentityRepository
        from ..postgres import PostgresDatabase
        return PostgresIdentityRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")


@lru_cache(maxsize=1)
def get_tenant_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite": return SQLiteTenantRepository()
    if backend == "postgres":
        dsn = os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when GRADSCOPE_DB_BACKEND=postgres")
        from .tenant import PostgresTenantRepository
        from ..postgres import PostgresDatabase
        return PostgresTenantRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")


@lru_cache(maxsize=1)
def get_telemetry_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite": return SQLiteTelemetryRepository()
    if backend == "postgres":
        dsn = os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when GRADSCOPE_DB_BACKEND=postgres")
        from .telemetry import PostgresTelemetryRepository
        from ..postgres import PostgresDatabase
        return PostgresTelemetryRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")


@lru_cache(maxsize=1)
def get_issue_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite": return SQLiteIssueRepository()
    if backend == "postgres":
        dsn=os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when GRADSCOPE_DB_BACKEND=postgres")
        from .issues import PostgresIssueRepository
        from ..postgres import PostgresDatabase
        return PostgresIssueRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")

@lru_cache(maxsize=1)
def get_event_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend == "sqlite":
        from .events import SQLiteEventRepository
        return SQLiteEventRepository()
    if backend == "postgres":
        dsn = os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when backend is postgres")
        from .events import PostgresEventRepository
        from ..postgres import PostgresDatabase
        return PostgresEventRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")

@lru_cache(maxsize=1)
def get_dataset_repository():
    backend=os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()
    if backend == "sqlite":
        from .datasets import SQLiteDatasetRepository
        return SQLiteDatasetRepository()
    if backend == "postgres":
        dsn=os.environ.get("GRADSCOPE_POSTGRES_DSN")
        if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when backend is postgres")
        from .datasets import PostgresDatasetRepository
        from ..postgres import PostgresDatabase
        return PostgresDatasetRepository(PostgresDatabase(dsn))
    raise ValueError("GRADSCOPE_DB_BACKEND must be sqlite or postgres")


@lru_cache(maxsize=1)
def get_analytics_repository():
    backend = os.environ.get("GRADSCOPE_DB_BACKEND", "sqlite").strip().lower()
    if backend != "postgres":
        return None
    dsn = os.environ.get("GRADSCOPE_POSTGRES_DSN")
    if not dsn: raise RuntimeError("GRADSCOPE_POSTGRES_DSN is required when backend is postgres")
    from .analytics import PostgresAnalyticsRepository
    from ..postgres import PostgresDatabase
    return PostgresAnalyticsRepository(PostgresDatabase(dsn))

@lru_cache(maxsize=1)
def get_security_repository():
    backend=os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()
    if backend != "postgres": return None
    dsn=os.environ.get("GRADSCOPE_POSTGRES_DSN")
    from .security import PostgresSecurityRepository
    from ..postgres import PostgresDatabase
    return PostgresSecurityRepository(PostgresDatabase(dsn))

@lru_cache(maxsize=1)
def get_incident_workflow_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower() != "postgres": return None
    dsn=os.environ.get("GRADSCOPE_POSTGRES_DSN")
    from .incident_workflow import PostgresIncidentWorkflowRepository
    from ..postgres import PostgresDatabase
    return PostgresIncidentWorkflowRepository(PostgresDatabase(dsn))

@lru_cache(maxsize=1)
def get_integration_repository():
    backend=os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()
    if backend == "postgres":
        # PostgreSQL outbox parity is the next repository migration step.
        return None
    from .sqlite_integrations import SQLiteIntegrationRepository
    return SQLiteIntegrationRepository()

@lru_cache(maxsize=1)
def get_incident_repository():
    backend=os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()
    if backend == "postgres":
        return get_incident_workflow_repository()
    from .sqlite_incidents import SQLiteIncidentRepository
    return SQLiteIncidentRepository()

@lru_cache(maxsize=1)
def get_security_domain_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()=="postgres": return get_security_repository()
    from .sqlite_security import SQLiteSecurityRepository
    return SQLiteSecurityRepository()

@lru_cache(maxsize=1)
def get_audit_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()=="postgres": return get_identity_repository()
    from .sqlite_audit import SQLiteAuditRepository
    return SQLiteAuditRepository()

@lru_cache(maxsize=1)
def get_telemetry_domain_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()=="postgres": return get_telemetry_repository()
    from .sqlite_telemetry import SQLiteTelemetryDomainRepository
    return SQLiteTelemetryDomainRepository()

@lru_cache(maxsize=1)
def get_organization_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()=="postgres": return get_tenant_repository()
    from .sqlite_organizations import SQLiteOrganizationRepository
    return SQLiteOrganizationRepository()

@lru_cache(maxsize=1)
def get_identity_domain_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()=="postgres": return get_identity_repository()
    from .sqlite_identity import SQLiteIdentityDomainRepository
    return SQLiteIdentityDomainRepository()

@lru_cache(maxsize=1)
def get_intervention_repository():
    if os.environ.get("GRADSCOPE_DB_BACKEND","sqlite").strip().lower()=="postgres": raise NotImplementedError("PostgreSQL intervention repository is not yet enabled")
    from .interventions import SQLiteInterventionRepository
    return SQLiteInterventionRepository()
