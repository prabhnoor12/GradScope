# Background workers

Run the worker under a supervisor in hosted deployments:

```bash
python -c "from gradscope.workers.runner import serve; serve()"
```

Each cycle delivers a bounded number of integration outbox events and checks
active incidents for SLA breaches. The worker is intentionally stateless; the
database outbox and SLA tables provide restart safety. Run only one scheduler
per deployment until distributed worker leases are added.
