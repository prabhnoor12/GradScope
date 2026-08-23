# PostgreSQL migration follow-up

The core hosted authorization, telemetry, analytics, incident, security-policy,
session, and incident-workflow paths are now available in PostgreSQL mode.

Incident lifecycle support is complete in PostgreSQL. Migration version 2 adds
the incident table and active-incident uniqueness constraint. High/critical
alert ingestion creates or updates the incident in the same transaction as the
alert, and lifecycle reads and transitions use the PostgreSQL repository.

Migration version 3 adds security policies, browser sessions, incident history,
comments, watchers, and links. Session inventory/revocation, organization
IP-policy checks, incident comments, history, links, and assignment now use
PostgreSQL repositories in PostgreSQL mode.

Next work:

1. Add PostgreSQL integration tests for concurrent writers and tenant
   isolation.
2. Add background worker scheduling for automatic SLA escalation and external
   notification integrations.

The current PostgreSQL path is suitable for hosted validation, but production
readiness still requires the live integration suite and operational escalation
worker to be exercised in a real deployment.
