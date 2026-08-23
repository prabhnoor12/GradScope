# GradScope: Sentry + Git Lens for ML Training

- 2-line attach for PyTorch and TensorFlow
- Gradient norms, weight updates, drift, anomaly alerts
- SQLite-backed history, incident-context export, event timelines, and gradient diffing
- Simple web dashboard + JSON API for live inspection
- Explainable Training Health Score with evidence and recommendations
- Git-aware runs (commit, branch, dirty state) for reproducible traces
- PyTorch and TensorFlow optimizer instrumentation
- Optional API-key authentication and per-run ownership

GradScope is currently a local-first debugging and observability library. The
supported local deployment is a single process using SQLite. PostgreSQL-backed
run lifecycle storage and connection pooling are now available behind the
`GRADSCOPE_DB_BACKEND=postgres` switch. The remaining legacy storage operations
are being migrated incrementally; do not advertise the full API as PostgreSQL
ready until those operations have repositories too.

---

## Install

GradScope is a regular Python library. Until it is published on PyPI you can use it as an editable dependency inside your project. A typical layout:

```bash
git clone https://github.com/your-org/gradscope
cd gradscope
pip install -e .
```

Once published:

```bash
pip install gradscope
```

GradScope has optional extras:

- `fastapi` / `uvicorn` for the web server
- `psutil` for richer system usage metrics

For development and tests, install the test tools in the project environment:

```bash
python -m pip install pytest pytest-timeout
python -m pytest -q --timeout=120
```

---

## Example Notebooks

- `notebooks/torch_mnist.ipynb` – minimal MNIST classifier with PyTorch
- `notebooks/tf_mnist.ipynb` – minimal MNIST classifier with TensorFlow/Keras
- `notebooks/torch_resnet_cifar10.ipynb` – ResNet-18 on CIFAR-10 with GradScope
- `notebooks/torch_large_scale_synthetic.ipynb` – large synthetic model to stress gradients and system usage

---

## Quickstart: PyTorch

Minimal integration with a standard training loop:

```python
from gradscope import attach

run = attach(model, optimizer, name="resnet50_cifar10", tags={"framework": "torch"})

for epoch in range(num_epochs):
    run.mark_epoch(epoch)
    for x, y in loader:
        optimizer.zero_grad()
        loss = criterion(model(x), y)
        loss.backward()
        optimizer.step()  # GradScope hooks into optimizer.step

        run.log_metric("loss", loss.item())
        # Optional: capture system usage alongside training
        run.log_system_metrics()

summary = run.summary()
run.close()
```

For automatic failure capture, prefer the context-manager form:

```python
with attach(model, optimizer, name="resnet50_cifar10") as run:
    for epoch in range(num_epochs):
        run.mark_epoch(epoch)
        for x, y in loader:
            optimizer.zero_grad()
            loss = criterion(model(x), y)
            loss.backward()
            optimizer.step()
            run.log_metric("loss", float(loss.detach()))
```

If the block raises, GradScope records the exception class, traceback, current
step/epoch, recent metrics, optimizer/model/runtime context, and recent flight
recorder steps before re-raising the original exception.

What you get:

- Per-layer gradient norms and weight updates
- Drift across epochs
- Alerts for vanishing/exploding gradients and anomalies
- Stored metrics for later analysis (loss, grad norms, system usage)

For lower-overhead monitoring on large models, sample instrumentation and
capture aggregate metrics only:

```python
run = attach(
    model,
    optimizer,
    config={
        "monitor_every_n_steps": 10,
        "capture_per_layer": False,
        "capture_update_norm": False,
    },
)
```

`monitor_every_n_steps` defaults to `1`. Per-layer capture defaults to enabled
for compatibility with the detailed diagnostics and diff APIs. Disable
`capture_update_norm` to avoid retaining a full copy of model parameters.

---

## Quickstart: TensorFlow / Keras

```python
from gradscope import attach

run = attach(model, model.optimizer, name="keras_mnist", tags={"framework": "tf"})

for epoch in range(num_epochs):
    run.mark_epoch(epoch)
    model.fit(ds, epochs=1)

    # custom metric
    val_loss = model.evaluate(val_ds, verbose=0)
    run.log_metric("val_loss", float(val_loss))

summary = run.summary()
run.close()
```

GradScope automatically instruments `optimizer.apply_gradients`.

---

## CLI Usage

After installing, the `gradscope` CLI becomes available:

```bash
gradscope list --limit 20
gradscope summary RUN_ID
gradscope diff epoch RUN_ID 1 5 --top-k 10
gradscope diff cross RUN_A RUN_B --epoch-a 5 --epoch-b 5
gradscope export RUN_ID --path run.json
gradscope diagnose RUN_ID
gradscope explain RUN_ID --format markdown
gradscope explain RUN_ID --baseline BASELINE_RUN_ID --format github
gradscope serve --host 0.0.0.0 --port 8000
```

Key commands:

- `list` – recent runs
- `summary` – high-level summary of a run
- `diff` – gradient diffs within or across runs
- `export` – export run data as JSON
- `diagnose` – quick health check for a run
- `explain` – evidence-based failure investigation with Markdown, JSON, or GitHub Actions output
- `serve` – start a FastAPI-based web server

The CLI does not currently provide a separate replay command. `export` creates
a diagnostic JSON bundle that can be archived or inspected by another tool.

---

## Dashboard

Start the embedded frontend with:

```bash
gradscope serve
```

Open `http://127.0.0.1:8000`. The dashboard uses the same API and RBAC rules
as the CLI. It provides run selection, diagnostics, failure context, alerts,
timeline events, performance health, run comparison, leaderboards, and issue
groups. No separate frontend server or Node.js toolchain is required.

When authentication is enabled, enter the API key in the dashboard's key field.
The browser keeps it in `sessionStorage` for the current session and sends it
only as the `x-gradscope-api-key` header; it is never placed in the URL.

## Core Concepts

### Runs

- Created via `attach(model, optimizer, ...)`.
- Stored in a local SQLite database (by default `.gradscope/gradscope.db`).
- Carry metadata: `name`, `tags`, environment, device, framework versions.
- Git metadata is stored automatically when available:
  - `env["git"]` – commit hash
  - `env["git_branch"]` – current branch
  - `env["git_dirty"]` – whether there are uncommitted changes
  - `env["git_diff"]` – bounded working-tree diff captured at run start
- Run lifecycle statuses are `created`, `running`, `completed`, `failed`, and
  `cancelled`.
- Failed runs may contain a structured `failure_context` object.

### Organizations, teams, and projects

Runs can remain local/unscoped, or be assigned to an explicit hierarchy:

```text
organization
└── team
    └── project
        └── training runs
```

Create the hierarchy through the admin API, grant a user an organization,
team, or project membership, then attach the run with its scope:

```python
run = attach(
    model,
    optimizer,
    api_key=user_api_key,
    org_id=organization_id,
    team_id=team_id,
    project_id=project_id,
)
```

Access is granted to the run owner, global admins, or users with an
organization-, team-, or project-scoped membership. Existing runs without a
scope continue to use their current owner-based behavior. Organization-scoped
`admin` memberships can manage teams and projects in their organization.
Creating organizations and changing memberships remains restricted to the
global `admin` role. `editor` and `viewer` memberships grant run visibility but
cannot administer hierarchy or memberships.

Management endpoints include:

- `POST /organizations`
- `POST /organizations/{org_id}/teams`
- `POST /organizations/{org_id}/projects`
- `POST /organizations/{org_id}/memberships`
- matching `GET` endpoints for listing each resource

### Performance visibility

GradScope exposes its own instrumentation cost and telemetry delivery health:

```python
with run.measure_step():
    loss = train_one_step(batch)

print(run.performance())
```

The report includes instrumentation overhead, average and p95 callback time,
training-step time, dropped telemetry, queue depth, writer latency, and writer
failures. It is also available at `GET /runs/{id}/performance` while a run is
active and is persisted in the run timeline after close. The overhead
percentage is calculated only when `measure_step()` surrounds training steps.

### Experiment leaderboards and control commands

Completed runs can be ranked from the same persisted metrics used by the API:

```bash
gradscope leaderboard --kind best_validation_score --metric val_loss
gradscope leaderboard --kind fastest_convergence --metric val_accuracy --direction max --threshold 0.90
gradscope leaderboard --kind most_stable_training --metric val_loss
```

Supported leaderboard kinds are `best_validation_score`,
`fastest_convergence`, `lowest_gpu_cost`, `most_stable_training`,
`lowest_memory_usage`, and `best_improvement`. A metric direction can be
specified explicitly with `--direction min|max`; runs without finite metric
data are reported as excluded rather than silently ranked.

Useful control commands include:

```bash
gradscope compare RUN_A RUN_B
gradscope explain RUN_ID
gradscope diff RUN_ID
gradscope reproduce RUN_ID --output-dir reproduction/
gradscope reproduce RUN_ID --path reproduction.json
gradscope export RUN_ID --path run.json
```

`reproduce` creates an evidence bundle and instructions but never executes
training code automatically. Use `--output-dir` to generate `bundle.json`,
`reproduce.sh`, and `reproduce.ps1`; use `--command` when the run did not store
`config["reproduction_command"]`. The leaderboard API is available at
`GET /leaderboards`, with `GET /leaderboards/kinds` listing supported rankings.

### CI health checks and issue groups

GradScope exposes a small CI-safe assertion:

```python
with attach(model, optimizer) as run:
    train_one_epoch()
    assert run.no_critical_alerts()
```

`run.assert_healthy()` raises an actionable assertion containing CI annotations.
The optional pytest plugin supports `--gradscope-run-id`,
`--gradscope-fail-on-critical`, and `--gradscope-ci-provider github|gitlab|jenkins`.
When GradScope is installed in the CI environment, a completed run can be
validated with:

```bash
pytest --gradscope-run-id RUN_ID --gradscope-fail-on-critical --gradscope-ci-provider github
```

Repeated alerts receive stable, tenant-scoped issue fingerprints using alert
and exception type, model, project hierarchy, Git commit, affected layer, and
dataset-version metadata when available. Use `GET /issues` and
`GET /issues/{issue_id}` to inspect occurrence counts and associated runs.

### Fast local profile

Use the opt-in fast profile when iteration speed matters:

```python
run = attach(model, optimizer, config={"profile": "fast"})
```

It samples every `fast_monitor_every_n_steps` steps, disables per-layer and
update-norm capture by default, and avoids detailed model inspection while
retaining asynchronous writes and incident capture. Override any setting in
the config. Use `run.performance()` and `run.measure_step()` to measure actual
overhead for your workload.

### Detailed comparison

`GET /compare/details?run_id=RUN_A&run_id=RUN_B` returns Git, configuration,
metric, and commit-to-commit deltas while applying normal run authorization.
The dashboard includes a compare panel that consumes this endpoint. The
existing `compare` endpoint remains compatible for summary comparisons.

### Gradients and Updates

- Each optimizer step (PyTorch) or `apply_gradients` call (TF) records:
  - Gradient norm / mean / max per parameter
  - Weight update norm per parameter
  - EMA-smoothed statistics and rolling windows

### Alerts

Generated automatically by `AlertRules` and stored via `Storage`:

- Vanishing / exploding gradients
- Z-score spikes per layer
- Metric NaN / Inf
- Metric spikes and plateaus
- Update spikes and stalls
- Failure attribution on exceptions

You can subscribe to alerts at runtime using `GradScopeRun.add_alert_handler`.
Alerts and metrics also drive a high-level `quick_diagnostics` report with
simple recommendations (e.g. "lower LR", "check loss for NaNs").

### Failure context and flight recorder

Runs can retain a bounded diagnostic history and associate safe training
metadata with each step:

```python
run = attach(model, optimizer, config={
    "incident_buffer_steps": 100,
    "capture_batch_metadata": True,
})
run.set_context(
    batch_id="train-0042",
    data_source="train",
    sample_count=len(x),
    input_shape=tuple(x.shape),
    input_dtype=str(x.dtype),
)
run.record_checkpoint("epoch-3", path="checkpoints/epoch-3.pt")
```

When an alert or exception occurs, GradScope persists the recent steps,
metrics, gradient/update summaries, optimizer learning rates, model summary,
runtime/device information, random-state indicators, git metadata, and full
traceback in the run's `failure_context`. Raw tensors and batches are reduced
to shape/dtype/device metadata rather than stored.

`set_context` is explicit metadata supplied by the training loop; GradScope
does not automatically inspect or store raw input batches. Context updates are
merged until `clear_context()` is called. `capture_batch_metadata` records the
capture policy in timeline events but does not discover batch metadata without
an explicit `set_context` call.

Useful runtime methods include:

```python
run.set_context(batch_id="batch-42", data_source="train", sample_count=64)
run.clear_context()
run.record_checkpoint("step-1000", path="model.pt")
run.internal_warning("custom_diagnostic", message="dataloader stalled")
```

The JSON API exposes the event timeline at
`/runs/{run_id}/timeline`. Health and writer diagnostics are available at
`/readyz` and `/metrics`.

---

## Analysis: Python API

All high-level helpers are imported from the top-level package:

```python
from gradscope import (
    attach,
    grad_diff,
    grad_diff_summary,
    run_summary,
    list_runs,
    compare_runs,
    grad_history,
    metric_history,
    quick_diagnostics,
    investigate_run,
    render_investigation,
    set_seed,
    get_device_info,
    get_framework_versions,
)
```

- Gradient diffs:

```python
delta = grad_diff(run_id, epoch_a=3, epoch_b=4)
summary = grad_diff_summary(run_id, 3, 4, top_k=5)
```

- Cross-run diffs:

```python
from gradscope.diff import grad_diff_cross_run

delta = grad_diff_cross_run("baseline", "new_model", epoch_a=5, epoch_b=5)
```

- Histories:

```python
g_hist = grad_history(run_id, "layer1.weight")
loss_hist = metric_history(run_id, "loss")
```

-- Diagnostics:

```python
diag = quick_diagnostics(run_id)
if not diag["ok"]:
    print("Issues:", diag["issues"])
    for rec in diag.get("recommendations", []):
        print("-", rec)
```

For an actionable incident report, use `investigate_run(run_id)` from Python or
`gradscope explain RUN_ID`. The command identifies the first failure step,
primary layer, gradient/update/loss changes, last healthy step, recommended
actions, and compares against the previous run by default. Pass
`--baseline RUN_ID` to choose the comparison explicitly. `--format github`
emits a GitHub Actions workflow annotation.

---

## Export and Repro

Use the export helpers to snapshot a run:

```python
from gradscope.export import export_run, export_run_json

bundle = export_run(run_id)
blob = export_run_json(run_id, path="run.json")
```

This includes run metadata, status, failure context, grad stats, updates,
alerts, drift, metrics, and the append-only event timeline.

---

## Web UI and JSON API (Optional)

If `fastapi` and `uvicorn` are installed:

```bash
gradscope serve --host 0.0.0.0 --port 8000
```

This starts a FastAPI app with a small built-in dashboard at `GET /`:

- Run picker with names and IDs
- Summary panel (`run_summary`)
- Diagnostics panel (`quick_diagnostics` + recommendations)
- Recent `loss` values
- Recent system metrics (`sys.cpu_percent`, `sys.rss`) when you call
  `run.log_system_metrics()` from your training loop.

The same app exposes JSON endpoints:

- `GET /runs` – list runs
- `GET /runs/{run_id}` – run metadata (config, env, tags)
- `GET /runs/{run_id}/summary` – summary
- `GET /runs/{run_id}/alerts` – alerts
- `GET /runs/{run_id}/metrics/{name}` – metric history (e.g. `loss`, `sys.cpu_percent`)
- `GET /runs/{run_id}/grads/{name}` – gradient history for a parameter
- `GET /runs/{run_id}/diagnostics` – diagnostics + recommendations
- `GET /runs/{run_id}/health` – explainable 0–100 Training Health Score,
  contributing factors, alert count, confidence, score version, and recommended
  actions. Scores are `healthy` (85–100), `degraded` (60–84), or `critical` (0–59).
- `GET /runs/{run_id}/root-cause` – evidence-ranked root-cause summary with
  primary cause, alternatives, confidence, occurrence window, supporting
  signals, evidence quality, limitations, and recommended action
- `GET /runs/{run_id}/remediation-plan` – prioritized advisory actions with
  evidence, risk, prerequisites, expected outcome, validation endpoint, stop
  condition, rollback guidance, and execution order
- `POST /runs/{run_id}/interventions` – record an advisory action and capture
  the baseline Training Health Score
- `GET /runs/{run_id}/interventions` – list intervention history
- `POST /runs/{run_id}/interventions/{intervention_id}/complete` – capture a
  follow-up score and classify the outcome as improved, unchanged, or worsened.
  The request may include `followup_run_id` to compare against a new authorized
  run; cross-tenant follow-up runs are rejected.
- `GET /compare?run_id=...&run_id=...` – compare runs

Additional endpoints:

- `GET /runs/{run_id}/timeline` - ordered event timeline, including optimizer steps, metrics, alerts, checkpoints, exceptions, and incident snapshots
- `GET /runs/{run_id}/incident-timeline` - unified ordered stream combining timeline events and alert evidence for incident investigation. Optional `focus_step` and `context_steps` query parameters return a narrow debugging window; events are grouped with an `incident_id`.
- `GET /runs/{run_id}/incidents` - list automatically created incidents.
- `POST /runs/{run_id}/incidents/{incident_id}/acknowledge` - acknowledge an incident.
- `POST /runs/{run_id}/incidents/{incident_id}/start` - move an incident into active investigation.
- `POST /runs/{run_id}/incidents/{incident_id}/resolve` - resolve an incident with an optional resolution.
- `POST /runs/{run_id}/incidents/{incident_id}/dismiss` - dismiss an incident with an optional reason.
- `GET /runs/{run_id}/incidents/{incident_id}/workflow` - retrieve incident history, comments, links, SLA, and review state.
- `POST /runs/{run_id}/incidents/{incident_id}/comments` - add a review comment.
- `POST /runs/{run_id}/incidents/{incident_id}/assign` - assign an owner or watcher.
- `POST /runs/{run_id}/incidents/{incident_id}/escalate` - record an SLA escalation.
- `POST /runs/{run_id}/incidents/{incident_id}/review` - save the post-incident review.
- `GET /runs/{run_id}/incidents/{incident_id}/report` - export the incident report as JSON.
- `GET /admin/security/audit` - search audit events; global-admin access required.
- `GET /admin/security/api-keys` - inspect API-key inventory.
- `GET /admin/security/service-accounts` - inspect service-account inventory.
- `GET /admin/security/sessions` and `DELETE /admin/security/sessions/{session_id}` - inspect and revoke browser sessions.
- `GET /healthz` - process liveness; returns `{"status":"ok"}`
- `GET /readyz` - database and writer readiness; returns HTTP 503 when unavailable
- `GET /metrics` - storage queue, write latency, failure, and writer health metrics
- `POST /auth/users` - create a user; admin authentication required
- `GET /auth/users` - list users; admin authentication required
- `GET /organizations` - list organizations visible to the authenticated user
- `POST /auth/me/rotate-key` - rotate the authenticated user's key
- `POST /auth/users/{user_id}/rotate-key` - rotate a user's key; admin required
- `DELETE /auth/users/{user_id}` - delete a non-admin user; admin required

### Authentication and run ownership

Authorization is separated from authentication. Authentication identifies the
user associated with an API key; centralized authorization policies decide what
that identity may do.

Global roles are `viewer`, `editor`, and `global_admin` (`admin` remains a
backwards-compatible legacy name). Scoped memberships use `viewer`, `editor`,
and `admin`, where a scoped `admin` is an organization/team/project
administrator rather than a global administrator.

The main permission groups are `runs:*`, `issues:*`, `projects:*`,
`memberships:*`, `organizations:manage`, `users:manage`, and `billing:manage`.
Project and team read endpoints require `projects:read`; project/team creation
requires `projects:manage`; membership management requires
`memberships:manage`. Organization creation and global user administration
remain restricted to `global_admin`.

Route handlers use shared authorization policies rather than inspecting role
strings directly. Existing `role="admin"` users and stored memberships remain
valid during this transition.

For a shared deployment, set `GRADSCOPE_ADMIN_API_KEY` and
`GRADSCOPE_REQUIRE_AUTH=true`. The admin key is used only to bootstrap the
`admin` user. Create additional users with:

```bash
curl -X POST http://localhost:8000/auth/users \
  -H "X-GradScope-API-Key: $GRADSCOPE_ADMIN_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"username":"researcher-a","role":"editor"}'
```

The response contains the user's API key once. Store it in a secret manager.
Roles include `viewer`, `editor`, `org_admin`, and `global_admin` (`admin` is
retained as a compatibility alias). Explicit permissions control read, write,
export, membership, organization, and project operations. Organization admins
are scoped to their own organization. When authentication is enabled,
pass the user's API key to `attach(..., api_key="USER_API_KEY")` or set
`GRADSCOPE_API_KEY` in the training process. GradScope derives ownership from
the authenticated identity; callers cannot choose another user's owner ID.
Legacy/local runs use owner `local` and remain available to unauthenticated
local development when authentication is disabled.

Authentication behavior:

- `GRADSCOPE_REQUIRE_AUTH=true` requires a valid user key for API access and
  training attachment.
- `GRADSCOPE_ADMIN_API_KEY` bootstraps the reserved `admin` user and requires
  authentication for normal API routes.
- `GRADSCOPE_API_KEY` is a legacy single-key admin mode. It is accepted by the
  server and by `attach()` and assigns runs to the `admin` owner.
- `/healthz` and `/readyz` are unauthenticated operational endpoints.
- `/metrics` is protected whenever authentication is enabled.
- API keys are stored as salted PBKDF2-SHA256 hashes. The plaintext key is
  returned only when a user is created or a key is rotated.
- Users can rotate their own key with `POST /auth/me/rotate-key`; admins can
  rotate or delete non-admin users with the corresponding `/auth/users/{id}`
  endpoints.
- SSO, SCIM, and MFA are not implemented yet. API keys and service accounts
  support expiration, revocation, scopes, and last-used metadata.
- Sensitive authentication, authorization, membership, invitation, export, and
  service-account events are recorded in the append-only audit log. Audit
  retrieval is restricted to global administrators.
- Invitation tokens are one-time and expire; users who do not yet exist can
  claim an invitation and create an account. Email delivery and OIDC onboarding
  are not included yet.

### Docker deployment

The included Compose deployment persists the SQLite database in a named
volume, runs as a non-root user, enables authentication, and exposes a health
endpoint:

```bash
$env:GRADSCOPE_ADMIN_API_KEY = "replace-with-a-long-random-secret"
docker compose up --build -d
curl http://localhost:8000/healthz
```

For production-like use, put TLS and a network boundary in front of the
container, keep `GRADSCOPE_ADMIN_API_KEY` in a secret manager, back up the
`/data` volume, and understand that SQLite plus a process-local writer is not a
high-availability or multi-process architecture.

---

## Performance Notes

- Buffered writes are controlled by `flush_interval` (default `50` steps).
- `monitor_every_n_steps` samples instrumentation to reduce overhead.
- `capture_per_layer=False` avoids per-layer history and uses aggregate norms.
- `capture_update_norm=False` avoids retaining a full model-parameter copy.
- `incident_buffer_steps=0` disables the in-memory flight recorder.
- Per-layer collection, timeline events, and system metrics can be expensive on
  very large or very frequent training loops; benchmark your workload.

### Configuration reference

Configuration can be supplied in `attach(..., config={...})`, through
`GradScopeConfig`, or with environment variables. Important settings include:

| Setting | Default | Purpose |
|---|---:|---|
| `flush_interval` / `GRADSCOPE_FLUSH_INTERVAL` | `50` | Steps between buffered gradient/update flushes |
| `monitor_every_n_steps` / `GRADSCOPE_MONITOR_EVERY_N_STEPS` | `1` | Sampling interval |
| `capture_per_layer` / `GRADSCOPE_CAPTURE_PER_LAYER` | `true` | Store per-layer gradient/update details |
| `capture_update_norm` / `GRADSCOPE_CAPTURE_UPDATE_NORM` | `true` | Track parameter update norms and retain previous parameters |
| `incident_buffer_steps` / `GRADSCOPE_INCIDENT_BUFFER_STEPS` | `100` | Recent steps retained for incident snapshots |
| `profile` | unset | Set to `fast` for opt-in low-overhead sampling |
| `fast_monitor_every_n_steps` / `GRADSCOPE_FAST_MONITOR_EVERY_N_STEPS` | `10` | Fast-profile sampling interval |
| `capture_model_details` / `GRADSCOPE_CAPTURE_MODEL_DETAILS` | `true` | Include detailed model metadata in failure context |
| `capture_batch_metadata` / `GRADSCOPE_CAPTURE_BATCH_METADATA` | `false` | Record the configured metadata-capture policy |
| `GRADSCOPE_DB` | `.gradscope/gradscope.db` | SQLite database path |
| `GRADSCOPE_DB_BACKEND` | `sqlite` | `sqlite` or `postgres` |
| `GRADSCOPE_POSTGRES_DSN` | unset | PostgreSQL DSN; required when backend is `postgres` |
| `GRADSCOPE_RATE_LIMIT_BACKEND` | `memory` | `memory` for local use or required `redis` for hosted deployments |
| `GRADSCOPE_REDIS_URL` | unset | Redis connection URL when the rate-limit backend is `redis` |
| `GRADSCOPE_IDP_PROVIDER` | unset | `oidc`, `saml`, `entra`, `okta`, or `google` |
| `GRADSCOPE_OIDC_ISSUER` / `GRADSCOPE_OIDC_CLIENT_ID` | unset | OIDC issuer and client configuration |
| `GRADSCOPE_SAML_METADATA_URL` | unset | SAML IdP metadata URL for the optional SAML adapter |
| `GRADSCOPE_SAML_SP_ENTITY_ID` / `GRADSCOPE_SAML_ACS_URL` | unset | Service-provider entity ID and assertion-consumer URL |
| `GRADSCOPE_SAML_IDP_ENTITY_ID` / `GRADSCOPE_SAML_SSO_URL` | unset | IdP entity ID and SSO redirect URL |
| `GRADSCOPE_SAML_IDP_X509_CERT` | unset | IdP signing certificate used to verify assertions |
| `GRADSCOPE_SAML_EMAIL_ATTRIBUTE` / `GRADSCOPE_SAML_GROUP_ATTRIBUTE` | `email` / `groups` | Assertion attribute names |
| `GRADSCOPE_SESSION_SECRET` | unset | At least 32 characters; signs browser sessions |
| `GRADSCOPE_IDP_GROUP_ROLE_MAP` | unset | Comma-separated mappings such as `ml-admins=org_admin,ml-viewers=viewer` |
| `GRADSCOPE_SCIM_ENABLED` | `false` | Enable protected SCIM 2.0 provisioning endpoints |
| `GRADSCOPE_SCIM_TOKEN` | unset | Bearer token required by the SCIM endpoint |
| `GRADSCOPE_REQUIRE_AUTH` | `false` | Require authenticated API and training access |
| `GRADSCOPE_ADMIN_API_KEY` | unset | Bootstrap reserved admin identity |
| `GRADSCOPE_API_KEY` | unset | Legacy single-key admin mode |
| `crash_timeout_seconds` / `GRADSCOPE_CRASH_TIMEOUT_SECONDS` | `300` | Stale-run recovery threshold |
| `api_rate_limit` / `GRADSCOPE_API_RATE_LIMIT` | `120` | Requests per rate-limit window |
| `api_rate_window_seconds` / `GRADSCOPE_API_RATE_WINDOW_SECONDS` | `60` | API rate-limit window |

Alert thresholds include vanishing/exploding gradients, gradient spikes,
metric spikes, z-score and coefficient-of-variation thresholds, alert warmup,
and minimum baseline samples. See `GradScopeConfig` in
`gradscope/config.py` for the complete list.

### Current limitations

The request pipeline now includes request correlation, safe error responses,
security headers, authentication adapters, and shared utility modules for
retry, time, IDs, networking, redaction, validation, and observability. The
existing Redis rate limiter remains the authoritative enforcement layer.

- SQLite remains the default and fully supported backend. PostgreSQL support is
  available for the run lifecycle, identity, organizations, teams, projects,
  memberships, invitations, API keys, service accounts, audit writes, and
  connection pooling. Metrics, gradients, alerts, and timelines now use the
  PostgreSQL telemetry repository in PostgreSQL mode. Issue groups and
  `run_issues` are also migrated with scoped queries. Security policies,
  browser sessions, and incident workflow tables are also included in the
  PostgreSQL migration set. Summary comparisons,
  standard leaderboard ranking, and run exports use PostgreSQL analytics
  repository queries when `GRADSCOPE_DB_BACKEND=postgres`. Detailed comparison
  evidence, specialized leaderboard scoring, health scoring, root-cause
  summaries, remediation plans, and incident timelines now use PostgreSQL
  repositories in PostgreSQL mode.
- The storage writer and listener registry are process-local for SQLite.
- Distributed multi-process training is not a first-class deployment mode.
- Enterprise authentication includes SAML ACS/session support, SCIM provisioning,
  and IdP group-to-role mapping. OIDC browser callbacks and MFA remain future
  integrations. Centralized permissions and scoped organization admins are
  reserved for installation-wide operations.
- Migration note: the remaining PostgreSQL work is detailed comparison evidence,
  specialized leaderboard scoring, remaining analytics, and final legacy
  `Storage` removal. Track this as the next database migration phase.
- The dashboard is intentionally lightweight: it provides run inspection and
  comparison, but not comments, assignments, notifications, or full issue
  workflow.
- Dataset versioning, checkpoint artifact upload, hyperparameter lineage, and
  source-file/PR annotations are not collected automatically.
- TensorFlow instrumentation relies on `optimizer.apply_gradients` and is most
  reliable in eager/custom training flows.

---

## Roadmap

### Automatic incident lifecycle

High and critical alerts now automatically create incidents. Repeated alerts with
the same run and alert type update the active incident instead of creating noise.
Incidents move through `open`, `acknowledged`, `in_progress`, `resolved`, or
`dismissed` using the protected endpoints:

- `GET /runs/{run_id}/incidents`
- `POST /runs/{run_id}/incidents/{incident_id}/acknowledge`
- `POST /runs/{run_id}/incidents/{incident_id}/start`
- `POST /runs/{run_id}/incidents/{incident_id}/resolve`
- `POST /runs/{run_id}/incidents/{incident_id}/dismiss`

Every lifecycle mutation is recorded in the audit log. A resolved incident is
terminal; a later matching alert starts a new incident, preserving incident
history. SQLite and PostgreSQL use the same lifecycle semantics. PostgreSQL
migrations create the incident table and active-incident uniqueness constraint,
and alert ingestion upserts incidents in the same transaction as the alert.
The workflow endpoint also exposes severity-based SLA deadlines, breach state,
escalation level, comments, assignment history, and post-incident review data.
The Incident Workspace can save a structured review and export a JSON incident
report through `GET /runs/{run_id}/incidents/{incident_id}/report`.

- PyPI release with versioning and changelog
- More built-in dashboards and visualizations
- Deeper integration with popular training frameworks (Lightning, Keras callbacks)
- Issue acknowledgement/assignment workflows, notifications, and Git provider links
- Durable multi-process/enterprise storage and authentication integrations
