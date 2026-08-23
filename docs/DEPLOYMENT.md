# Production deployment

## Docker Compose

Copy `.env.example` to `.env`, set a long `POSTGRES_PASSWORD` and
`GRADSCOPE_ADMIN_API_KEY`, then run:

```bash
docker compose up -d
curl http://localhost:8000/readyz
```

Compose uses PostgreSQL for durable storage and Redis for distributed rate
limits. Do not expose PostgreSQL or Redis directly to the public network.

## Kubernetes / Helm

Create external PostgreSQL and Redis first, then install:

```bash
helm upgrade --install gradscope deploy/helm/gradscope \
  --set image.repository=registry.example.com/gradscope \
  --set image.tag=0.1.0 \
  --set postgres.dsn='postgresql://...' \
  --set redis.url='redis://...' \
  --set-string auth.adminApiKeySecret=gradscope-admin
```

Use Kubernetes Secrets or an external secret manager for credentials. The
chart intentionally does not deploy PostgreSQL or Redis; managed services are
recommended for production.

## Private, VPC, and air-gapped deployments

Build the image in a connected environment, scan it, push it to a private
registry, and mirror the exact image plus Python wheels into the restricted
environment. Set `imagePullPolicy=IfNotPresent`, use internal PostgreSQL and
Redis endpoints, and disable public ingress. Keep SAML/OIDC endpoints reachable
only through the approved identity path.

## Backup and restore

Back up PostgreSQL with `pg_dump --format=custom` and test restores regularly:

```bash
pg_dump --format=custom --file=gradscope.dump "$GRADSCOPE_POSTGRES_DSN"
pg_restore --clean --if-exists --dbname="$RESTORE_DSN" gradscope.dump
```

Redis is operational state only; it may be rebuilt, but PostgreSQL is the
system of record. Back up encryption keys, deployment manifests, and secret
references separately. Restore into an isolated database, run `/readyz`, and
verify tenant isolation before switching traffic.

The Kubernetes operator is intentionally deferred until the Helm deployment,
backup process, and upgrade/rollback procedures have been exercised in a real
cluster.
