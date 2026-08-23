import json
import math
from typing import Dict, List, Optional, Tuple

from .storage import Storage


def _ensure_conn():
    conn = Storage._conn
    if conn is None:
        Storage.init()
        conn = Storage._conn
    return conn


def run_summary(run_id: str) -> Dict:
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        return get_analytics_repository().run_summary(run_id)
    conn = _ensure_conn()
    Storage.flush_pending()
    if not Storage.run_exists(run_id):
        # Preserve support for legacy/imported alert-only records. API routes
        # perform an explicit run existence check before calling this helper.
        related = conn.execute("SELECT 1 FROM alerts WHERE run_id=? LIMIT 1", (run_id,)).fetchone()
        if related is None:
            raise ValueError("unknown run_id")
    cur = conn.execute(
        "SELECT max(step), max(epoch) FROM grad_stats WHERE run_id=?",
        (run_id,),
    )
    step_epoch = cur.fetchone() or (None, None)
    last_step, last_epoch = step_epoch
    cur = conn.execute(
        "SELECT type, severity, count(*) FROM alerts WHERE run_id=? GROUP BY type, severity",
        (run_id,),
    )
    alerts = cur.fetchall()
    alert_counts = {}
    for t, s, c in alerts:
        key = f"{t}:{s}"
        alert_counts[key] = c
    cur = conn.execute(
        "SELECT epoch, name, drift_norm FROM drift WHERE run_id=?",
        (run_id,),
    )
    drift_rows = cur.fetchall()
    drift_by_layer = {}
    for epoch, name, d in drift_rows:
        acc = drift_by_layer.get(name)
        if acc is None:
            drift_by_layer[name] = [d, 1]
        else:
            acc[0] += d
            acc[1] += 1
    top_drift = []
    for name, (tot, cnt) in drift_by_layer.items():
        top_drift.append((name, tot / max(cnt, 1)))
    top_drift.sort(key=lambda x: x[1], reverse=True)
    top_drift = top_drift[:10]
    cur = conn.execute(
        "SELECT name, avg(norm) AS n FROM grad_stats WHERE run_id=? GROUP BY name ORDER BY n DESC LIMIT 10",
        (run_id,),
    )
    hot_layers = cur.fetchall()
    return {
        "run_id": run_id,
        "last_step": last_step,
        "last_epoch": last_epoch,
        "alert_counts": alert_counts,
        "top_drift": top_drift,
        "hot_layers": hot_layers,
    }


def list_runs(limit: int = 50, include_failure_context: bool = False, user_id: Optional[str] = None) -> List[Dict]:
    conn = _ensure_conn()
    if user_id is None:
        cur = conn.execute("SELECT run_id, ts, framework, config, env, status, owner_id, failure_context, org_id, team_id, project_id FROM runs ORDER BY ts DESC LIMIT ?", (limit,))
    else:
        cur = conn.execute(
            "SELECT r.run_id, r.ts, r.framework, r.config, r.env, r.status, r.owner_id, r.failure_context, r.org_id, r.team_id, r.project_id FROM runs r "
            "WHERE r.owner_id=? OR EXISTS (SELECT 1 FROM memberships m WHERE m.user_id=? AND m.status='active' AND m.org_id=r.org_id "
            "AND (m.team_id IS NULL AND m.project_id IS NULL OR m.project_id=r.project_id OR m.team_id=r.team_id AND m.project_id IS NULL)) "
            "ORDER BY r.ts DESC LIMIT ?", (user_id, user_id, limit))
    rows = cur.fetchall()
    out: List[Dict] = []
    import json

    for run_id, ts, framework, config, env, status, owner_id, failure_context, org_id, team_id, project_id in rows:
        cfg = json.loads(config or "{}")
        env_obj = json.loads(env or "{}")
        out.append(
            {
                "run_id": run_id,
                "ts": ts,
                "framework": framework,
                "config": cfg,
                "env": env_obj,
                "name": cfg.get("name"),
                "tags": cfg.get("tags", {}),
                "status": status,
                "owner_id": owner_id,
                "org_id": org_id,
                "team_id": team_id,
                "project_id": project_id,
            }
        )
        if include_failure_context:
            try:
                out[-1]["failure_context"] = json.loads(failure_context or "{}") if failure_context else None
            except (TypeError, ValueError):
                out[-1]["failure_context"] = None
    return out


def compare_runs(run_ids: List[str]) -> Dict:
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        return get_analytics_repository().compare(run_ids)
    summaries = [run_summary(rid) for rid in run_ids]
    combined_alerts: Dict[str, Dict[str, int]] = {}
    for s in summaries:
        for key, count in s["alert_counts"].items():
            d = combined_alerts.get(key)
            if d is None:
                d = {}
                combined_alerts[key] = d
            d[s["run_id"]] = count
    return {"runs": summaries, "alert_matrix": combined_alerts}


def compare_runs_detailed(run_ids: List[str]) -> Dict:
    """Compare reproducibility and training signals across runs."""
    if not run_ids:
        raise ValueError("at least one run_id is required")
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        return get_analytics_repository().compare_detailed(run_ids)
    conn = _ensure_conn()
    Storage.flush_pending()
    details = []
    metric_values = {}
    for run_id in run_ids:
        row = conn.execute("SELECT config, env, status FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("unknown run_id")
        config = json.loads(row[0] or "{}")
        env = json.loads(row[1] or "{}")
        metrics = {}
        series = {}
        for name, value in conn.execute("SELECT name, value FROM metrics WHERE run_id=? ORDER BY step", (run_id,)):
            metrics.setdefault(name, []).append(value)
        for name, values in metrics.items():
            finite = [float(value) for value in values if value is not None and math.isfinite(float(value))]
            if finite:
                series[name] = {"first": finite[0], "last": finite[-1], "min": min(finite), "max": max(finite), "samples": len(finite)}
        metric_values[run_id] = {name: values[-1] for name, values in metrics.items() if values}
        issue_rows = conn.execute("SELECT issue_id FROM run_issues WHERE run_id=?", (run_id,)).fetchall()
        from .reproduce import _redact
        details.append({"run_id": run_id, "status": row[2], "git": {"commit": env.get("git"), "branch": env.get("git_branch"), "dirty": env.get("git_dirty")}, "config": _redact(config), "metrics": metric_values[run_id], "signals": series, "issue_ids": [item[0] for item in issue_rows]})
    baseline = details[0]
    deltas = []
    for item in details[1:]:
        names = sorted(set(baseline["metrics"]) | set(item["metrics"]))
        metric_delta = {name: (item["metrics"].get(name) - baseline["metrics"].get(name)) if name in item["metrics"] and name in baseline["metrics"] else None for name in names}
        config_changes = {key: (baseline["config"].get(key), item["config"].get(key)) for key in set(baseline["config"]) | set(item["config"]) if baseline["config"].get(key) != item["config"].get(key)}
        deltas.append({"run_id": item["run_id"], "baseline_run_id": baseline["run_id"], "metric_delta": metric_delta, "config_changes": config_changes, "git_changed": item["git"].get("commit") != baseline["git"].get("commit"), "shared_issue_ids": sorted(set(item["issue_ids"]) & set(baseline["issue_ids"])), "failure_repeatability": "same_issue" if set(item["issue_ids"]) & set(baseline["issue_ids"]) else "different_or_unresolved"})
    return {"runs": details, "deltas": deltas}


def grad_history(run_id: str, name: str) -> List[Dict]:
    conn = _ensure_conn()
    cur = conn.execute(
        "SELECT epoch, avg(norm) FROM grad_stats WHERE run_id=? AND name=? GROUP BY epoch ORDER BY epoch ASC",
        (run_id, name),
    )
    rows = cur.fetchall()
    return [{"epoch": e, "norm": n} for e, n in rows]


def metric_history(run_id: str, name: str) -> List[Dict]:
    conn = _ensure_conn()
    cur = conn.execute(
        "SELECT step, epoch, value FROM metrics WHERE run_id=? AND name=? ORDER BY step ASC",
        (run_id, name),
    )
    rows = cur.fetchall()
    return [
        {"step": step, "epoch": epoch, "value": value}
        for step, epoch, value in rows
    ]


def quick_diagnostics(run_id: str) -> Dict:
    s = run_summary(run_id)
    alerts = s["alert_counts"]
    bad_types = [
        "explode_gradient:critical",
        "run_failure:critical",
        "metric_nan:critical",
        "metric_inf:critical",
    ]
    issues = []
    for key in bad_types:
        c = alerts.get(key, 0)
        if c:
            issues.append({"type": key, "count": c})

    ok = not issues

    recommendations = []
    if alerts.get("explode_gradient:critical", 0):
        recommendations.append("Gradients exploded; consider lowering learning rate or using gradient clipping.")
    if alerts.get("metric_nan:critical", 0) or alerts.get("metric_inf:critical", 0):
        recommendations.append("Metrics contain NaN/Inf; check loss function, data preprocessing, and numerical stability.")
    if alerts.get("run_failure:critical", 0):
        recommendations.append("Run failed; inspect the last few alerts and training logs for root cause.")
    if alerts.get("vanish_gradient:high", 0):
        recommendations.append("Gradients vanishing; consider increasing learning rate or revisiting network depth/activation.")
    if alerts.get("metric_plateau:info", 0):
        recommendations.append("Primary metric plateaued; consider learning rate schedule, regularization, or model capacity.")

    return {
        "run_id": run_id,
        "status": Storage.get_run_status(run_id),
        "ok": ok,
        "issues": issues,
        "summary": s,
        "recommendations": recommendations,
    }


_SEVERITY_RANK = {"critical": 4, "high": 3, "warning": 2, "info": 1}


def _mean(values: List[float]) -> Optional[float]:
    values = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return sum(values) / len(values) if values else None


def _ratio(current: Optional[float], baseline: Optional[float]) -> Optional[float]:
    if current is None or baseline is None or abs(baseline) < 1e-12:
        return None
    return current / abs(baseline)


def _run_data(run_id: str) -> Tuple[Dict, List[Dict], List[Dict], List[Dict], List[Dict]]:
    conn = _ensure_conn()
    Storage.flush_pending()
    row = conn.execute(
        "SELECT run_id, ts, framework, config, env, status, failure_context FROM runs WHERE run_id=?", (run_id,)
    ).fetchone()
    if row is None:
        raise ValueError("unknown run_id")
    run = {
        "run_id": row[0], "ts": row[1], "framework": row[2],
        "config": json.loads(row[3] or "{}"), "env": json.loads(row[4] or "{}"),
        "status": row[5],
        "failure_context": json.loads(row[6] or "{}") if row[6] else None,
    }
    grads = [dict(step=s, epoch=e, name=n, norm=v) for s, e, n, v in conn.execute(
        "SELECT step, epoch, name, norm FROM grad_stats WHERE run_id=? ORDER BY step", (run_id,)
    )]
    updates = [dict(step=s, epoch=e, name=n, update_norm=v) for s, e, n, v in conn.execute(
        "SELECT step, epoch, name, update_norm FROM weight_updates WHERE run_id=? ORDER BY step", (run_id,)
    )]
    metrics = [dict(step=s, epoch=e, name=n, value=v) for s, e, n, v in conn.execute(
        "SELECT step, epoch, name, value FROM metrics WHERE run_id=? ORDER BY step", (run_id,)
    )]
    alerts = []
    for s, e, t, message, severity, evidence, confidence, dedupe_key in conn.execute(
        "SELECT step, epoch, type, message, severity, evidence, confidence, dedupe_key "
        "FROM alerts WHERE run_id=? ORDER BY step, rowid", (run_id,)
    ):
        try:
            evidence = json.loads(evidence or "{}")
        except (TypeError, ValueError):
            evidence = {}
        alerts.append(dict(step=s, epoch=e, type=t, message=message, severity=severity,
                           evidence=evidence, confidence=confidence, dedupe_key=dedupe_key))
    return run, grads, updates, metrics, alerts


def _latest_baseline(run_id: str) -> Optional[str]:
    conn = _ensure_conn()
    row = conn.execute(
        "SELECT run_id FROM runs WHERE run_id<>? ORDER BY ts DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row[0] if row else None


def _series_summary(rows: List[Dict], value_key: str, start_step: Optional[int], name: Optional[str] = None) -> Dict:
    selected = [r for r in rows if name is None or r.get("name") == name]
    selected.sort(key=lambda r: (r.get("step") is None, r.get("step") or 0))
    before = [r[value_key] for r in selected if start_step is None or r.get("step") is None or r["step"] < start_step]
    after = [r[value_key] for r in selected if start_step is None or r.get("step") is None or r["step"] >= start_step]
    baseline = _mean(before[-10:] if before else [r[value_key] for r in selected[:10]])
    current = _mean(after[-10:] if after else [r[value_key] for r in selected[-10:]])
    return {"baseline": baseline, "current": current, "ratio": _ratio(current, baseline)}


def investigate_run(run_id: str, baseline_run_id: Optional[str] = None) -> Dict:
    """Build a machine-readable, evidence-backed failure investigation report."""
    run, grads, updates, metrics, alerts = _run_data(run_id)
    critical = [a for a in alerts if a["severity"] in {"critical", "high"}]
    first = min(critical or alerts, key=lambda a: (a["step"] is None, a["step"] or 0)) if (critical or alerts) else None
    begin_step = first["step"] if first else None
    candidates = sorted(alerts, key=lambda a: (-_SEVERITY_RANK.get(a["severity"], 0), a["step"] is None, a["step"] or 0))
    primary = candidates[0] if candidates else None
    layer = (primary or {}).get("evidence", {}).get("layer")
    if layer is None and grads:
        grouped = {}
        for row in grads:
            grouped.setdefault(row["name"], []).append(row["norm"])
        layer = max(grouped, key=lambda n: _mean(grouped[n]) or 0)
    grad = _series_summary(grads, "norm", begin_step, layer)
    update = _series_summary(updates, "update_norm", begin_step, layer)
    loss_name = next((r["name"] for r in metrics if r["name"].lower() in {"loss", "train_loss", "training_loss"}), None)
    loss = _series_summary(metrics, "value", begin_step, loss_name) if loss_name else {"baseline": None, "current": None, "ratio": None}
    observed_steps = [r["step"] for r in grads + updates + metrics if r["step"] is not None]
    last_healthy = max((s for s in observed_steps if begin_step is None or s < begin_step), default=None)
    if primary:
        issue = primary["message"]
        what_failed = f"{primary['type']}: {issue}"
    elif run["status"] == "failed":
        what_failed = "Run failed without a recorded alert."
        issue = what_failed
    else:
        what_failed = "No critical training failure detected."
        issue = what_failed
    recommendations = []
    types = {a["type"] for a in alerts}
    if "explode_gradient" in types or "grad_layer_spike" in types:
        recommendations += ["Reduce the learning rate by 2–5x.", "Enable gradient clipping."]
    if "metric_nan" in types or "metric_inf" in types:
        recommendations.append("Check loss inputs, data preprocessing, and numerical stability.")
    if "vanish_gradient" in types:
        recommendations.append("Inspect initialization, activation saturation, and learning-rate settings.")
    if not recommendations:
        recommendations.append("Inspect the first alert and compare the last healthy checkpoint with the failure step.")
    baseline = None
    comparison = None
    if baseline_run_id is None:
        baseline_run_id = _latest_baseline(run_id)
    if baseline_run_id:
        b_run, b_grads, b_updates, b_metrics, b_alerts = _run_data(baseline_run_id)
        baseline = {"run_id": baseline_run_id, "status": b_run["status"], "alert_count": len(b_alerts)}
        comparison = {
            "alert_count_delta": len(alerts) - len(b_alerts),
            "gradient_ratio": _ratio(grad["current"], _series_summary(b_grads, "norm", None, layer)["current"]),
            "loss_ratio": _ratio(loss["current"], _series_summary(b_metrics, "value", None, loss_name)["current"]) if loss_name else None,
        }
    return {
        "run": run, "detected": bool(critical) or run["status"] == "failed",
        "failure_step": begin_step, "last_healthy_step": last_healthy,
        "what_failed": what_failed, "primary_issue": issue, "primary_layer": layer,
        "evidence": {"gradient": grad, "loss": loss, "update": update},
        "alerts": alerts, "recommendations": recommendations,
        "baseline": baseline, "comparison": comparison,
    }


def render_investigation(report: Dict, format: str = "markdown") -> str:
    """Render an investigation report as markdown, JSON, or GitHub annotation."""
    if format == "json":
        return json.dumps(report, indent=2, sort_keys=True)
    step = report.get("failure_step")
    title = f"Training failure detected at step {step:,}" if step is not None else "Training investigation"
    if format in {"github", "github-actions"}:
        level = "error" if report["detected"] else "notice"
        return f"::{level} file=training, title=GradScope::{report['primary_issue']} (run {report['run']['run_id']})"
    def fmt(value):
        return "n/a" if value is None else f"{value:.3g}"
    ev = report["evidence"]
    lines = [title, "", "Primary issue:", report["primary_issue"], ""]
    if report["primary_layer"]:
        lines += [f"Most responsible layer: {report['primary_layer']}", ""]
    lines += ["Evidence:", f"- Gradient norm: {fmt(ev['gradient']['baseline'])} → {fmt(ev['gradient']['current'])}"
              + (f" ({fmt(ev['gradient']['ratio'])}x)" if ev["gradient"]["ratio"] is not None else ""),
              f"- Loss: {fmt(ev['loss']['baseline'])} → {fmt(ev['loss']['current'])}"
              + (f" ({fmt(ev['loss']['ratio'])}x)" if ev["loss"]["ratio"] is not None else ""),
              f"- Update norm: {fmt(ev['update']['baseline'])} → {fmt(ev['update']['current'])}"
              + (f" ({fmt(ev['update']['ratio'])}x)" if ev["update"]["ratio"] is not None else ""), ""]
    lines += [f"Last healthy step: {report['last_healthy_step'] if report['last_healthy_step'] is not None else 'n/a'}", "", "Try next:"]
    lines += [f"{i}. {item}" for i, item in enumerate(report["recommendations"], 1)]
    if report.get("baseline"):
        lines += ["", f"Baseline comparison ({report['baseline']['run_id']}): {report['comparison']['alert_count_delta']:+d} alerts"]
    return "\n".join(lines)


