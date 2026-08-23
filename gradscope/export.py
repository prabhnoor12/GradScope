import json
from typing import Dict, Iterable, Optional

from .storage import Storage


def export_run(run_id: str, include_metrics: bool = True, include_alerts: bool = True) -> Dict:
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        return get_analytics_repository().export_run(run_id, include_metrics, include_alerts)
    conn = Storage._conn
    if conn is None:
        Storage.init()
        conn = Storage._conn
    Storage.flush_pending()
    cur = conn.execute("SELECT ts, framework, config, env, status, failure_context FROM runs WHERE run_id=?", (run_id,))
    run = cur.fetchone()
    if run is None:
        raise ValueError("unknown run_id")
    cur = conn.execute("SELECT step, epoch, name, norm, mean, max FROM grad_stats WHERE run_id=?", (run_id,))
    grads = [
        {"step": s, "epoch": e, "name": n, "norm": a, "mean": b, "max": c}
        for (s, e, n, a, b, c) in cur.fetchall()
    ]
    cur = conn.execute("SELECT step, epoch, name, update_norm FROM weight_updates WHERE run_id=?", (run_id,))
    upd = [
        {"step": s, "epoch": e, "name": n, "update_norm": u}
        for (s, e, n, u) in cur.fetchall()
    ]
    alerts = []
    if include_alerts:
        cur = conn.execute("SELECT step, epoch, type, message, severity FROM alerts WHERE run_id=?", (run_id,))
        alerts = [
            {"step": s, "epoch": e, "type": t, "message": m, "severity": sev}
            for (s, e, t, m, sev) in cur.fetchall()
        ]
    cur = conn.execute("SELECT epoch, name, drift_norm FROM drift WHERE run_id=?", (run_id,))
    drift = [
        {"epoch": e, "name": n, "drift_norm": d}
        for (e, n, d) in cur.fetchall()
    ]
    metrics = []
    if include_metrics:
        cur = conn.execute("SELECT step, epoch, name, value FROM metrics WHERE run_id=?", (run_id,))
        metrics = [
            {"step": s, "epoch": e, "name": n, "value": v}
            for (s, e, n, v) in cur.fetchall()
        ]
    events = []
    cur = conn.execute("SELECT id, ts_ns, step, epoch, event_type, severity, message, payload FROM run_events WHERE run_id=? ORDER BY id", (run_id,))
    for event_id, ts_ns, step, epoch, event_type, severity, message, payload in cur.fetchall():
        try:
            payload = json.loads(payload or "{}")
        except (TypeError, ValueError):
            payload = {}
        events.append({"id": event_id, "ts_ns": ts_ns, "step": step, "epoch": epoch, "event_type": event_type, "severity": severity, "message": message, "payload": payload})
    return {
        "run": {
            "run_id": run_id,
            "ts": run[0],
            "framework": run[1],
            "config": json.loads(run[2] or "{}"),
            "env": json.loads(run[3] or "{}"),
            "status": run[4],
            "failure_context": json.loads(run[5] or "{}") if run[5] else None,
        },
        "grad_stats": grads,
        "weight_updates": upd,
        "alerts": alerts,
        "drift": drift,
        "metrics": metrics,
        "events": events,
    }


def export_runs(run_ids: Iterable[str]) -> Dict:
    return {rid: export_run(rid) for rid in run_ids}


def export_run_json(run_id: str, path: Optional[str] = None, **kwargs) -> str:
    data = export_run(run_id, **kwargs)
    blob = json.dumps(data, separators=(",", ":"))
    if path is not None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(blob)
    return blob
