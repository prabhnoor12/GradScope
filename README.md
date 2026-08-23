# GradScope

GradScope is a focused, local-first library that watches training loops and explains when gradients, metrics, weight updates, or the run itself go bad.

- 2-line attach for PyTorch and TensorFlow
- Automatic collection of gradients, updates, drift, and metrics
- Alerting, summaries, diffing, incident context, timeline events, export, CLI, and web API
- Bounded flight recorder for the steps leading up to an alert or exception
- Reproduction bundles, CI health assertions, issue grouping, fast-profile sampling, and detailed run comparison
- Optional organization/team/project scoping with membership-based run access
- Lightweight FastAPI dashboard for quick inspection of runs
- Git-aware run metadata (commit, branch, dirty state, bounded diff) for reproducibility

It currently targets local development and small shared deployments backed by
SQLite. Partial PostgreSQL support is available for hosted migration work, but
the full API is not yet a high-availability, multi-tenant enterprise service.

Production deployment assets are available in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md),
including Docker Compose with PostgreSQL/Redis and a Helm chart for external
managed services.

For full documentation and examples, see [docs/README.md](docs/README.md).

Start the local dashboard with:

```bash
gradscope serve
```

Then open `http://127.0.0.1:8000`.

## Event ingestion and release correlation

GradScope now includes a project-scoped event ingestion path for Python
services, training jobs, and workers. Create a publish-only project DSN through
the authenticated API, then configure the SDK:

```python
from gradscope.sdk import init

client = init(
    "https://gradscope.example.com/proj_...secret",
    environment="production",
    release="trainer@2026.08.20",
)
client.set_context("dataset", {"version": "ds_123"})
client.capture_message("training worker started")
```

The SDK buffers events asynchronously, retries transient delivery failures,
and never uses administrative API credentials. Applications should avoid
placing secrets or raw sensitive payloads in event fields. Events are idempotent
by `event_id` and are stored with organization, project, run, dataset, release,
trace, and span correlation fields. PostgreSQL is the hosted backend; SQLite
provides local and test parity.

## Dataset commits

GradScope tracks dataset history without copying customer data. Commit a
manifest of external files, checksums, sizes, row counts, and schema hashes;
GradScope creates an immutable dataset commit that can be tagged, compared,
and rolled back:

```bash
gradscope dataset create org_123 project_123 customer-events
gradscope dataset commit dset_123 manifest.json --source-uri s3://bucket/events
gradscope dataset diff dset_123 ds_old ds_new
gradscope dataset tag dset_123 production ds_new
```

Dataset commits can be attached to runs with `--run-id` or through the API.
Diffs report changed files, checksums, schemas, row counts, and linked runs.
Raw data remains in the external URI supplied by the customer.
