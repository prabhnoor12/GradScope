"""Evidence-backed experiment leaderboards built from persisted run metrics."""

from __future__ import annotations

import math
import statistics
from typing import Dict, List, Optional

from .report import list_runs
from .storage import Storage
from .repositories import get_telemetry_repository


_KINDS = {
    "best_validation_score",
    "fastest_convergence",
    "lowest_gpu_cost",
    "most_stable_training",
    "lowest_memory_usage",
    "best_improvement",
}

_DEFAULT_METRICS = {
    "best_validation_score": "val_loss",
    "fastest_convergence": "val_loss",
    "lowest_gpu_cost": "sys.gpu_mem.0",
    "most_stable_training": "val_loss",
    "lowest_memory_usage": "sys.gpu_mem.0",
    "best_improvement": "val_loss",
}


def _values(run_id: str, metric: str) -> List[Dict]:
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        return [{"step": step, "value": float(value)} for step, _epoch, value in get_telemetry_repository().fetch_metrics(run_id, metric, 100000) if value is not None and math.isfinite(float(value))][::-1]
    conn = Storage._conn
    if conn is None:
        Storage.init()
        conn = Storage._conn
    Storage.flush_pending()
    return [{"step": step, "value": float(value)} for step, value in conn.execute(
        "SELECT step, value FROM metrics WHERE run_id=? AND name=? ORDER BY step ASC", (run_id, metric)
    ) if value is not None and math.isfinite(float(value))]


def _direction(metric: str, direction: Optional[str]) -> str:
    if direction in {"min", "max"}:
        return direction
    return "min" if any(token in metric.lower() for token in ("loss", "error", "latency", "memory", "cost")) else "max"


def _best(values: List[Dict], direction: str) -> Dict:
    return min(values, key=lambda point: point["value"]) if direction == "min" else max(values, key=lambda point: point["value"])


def _score(kind: str, run: Dict, metric: str, direction: str, threshold: Optional[float], baseline_values: Optional[List[Dict]]) -> Optional[Dict]:
    run_id = run["run_id"]
    values = _values(run_id, metric)
    if kind in {"best_validation_score", "best_improvement"}:
        if not values:
            return None
        best = _best(values, direction)
        value = best["value"]
        if kind == "best_improvement":
            if not baseline_values:
                return None
            baseline = _best(baseline_values, direction)["value"]
            improvement = (baseline - value) if direction == "min" else (value - baseline)
            return {"score": improvement, "metric": metric, "value": value, "baseline": baseline, "step": best["step"]}
        return {"score": value, "metric": metric, "value": value, "step": best["step"]}
    if kind == "fastest_convergence":
        if threshold is None or not values:
            return None
        for point in values:
            if point["step"] is None:
                continue
            reached = point["value"] <= threshold if direction == "min" else point["value"] >= threshold
            if reached:
                return {"score": point["step"], "metric": metric, "value": point["value"], "threshold": threshold}
        return None
    if kind == "most_stable_training":
        if len(values) < 2:
            return None
        numbers = [point["value"] for point in values]
        mean = statistics.fmean(numbers)
        if abs(mean) < 1e-12:
            return None
        return {"score": statistics.pstdev(numbers) / abs(mean), "metric": metric, "value": numbers[-1], "samples": len(numbers)}
    if kind == "lowest_memory_usage":
        candidates = [point for point in values]
        if not candidates:
            return None
        return {"score": max(point["value"] for point in candidates), "metric": metric, "value": max(point["value"] for point in candidates), "samples": len(candidates)}
    if kind == "lowest_gpu_cost":
        if not values:
            return None
        conn = Storage._conn
        row = conn.execute("SELECT started_at, finished_at FROM runs WHERE run_id=?", (run_id,)).fetchone()
        duration = max((row[1] or row[0] or 0) - (row[0] or 0), 0) if row else 0
        if duration <= 0:
            return None
        peak_memory = max(point["value"] for point in values)
        return {"score": peak_memory * duration, "metric": metric, "value": peak_memory, "duration_seconds": duration}
    return None


def leaderboard(kind: str = "best_validation_score", metric: Optional[str] = None, limit: int = 10, direction: Optional[str] = None, threshold: Optional[float] = None, baseline_run_id: Optional[str] = None, run_ids: Optional[set] = None) -> Dict:
    if kind not in _KINDS:
        raise ValueError(f"unknown leaderboard: {kind}")
    if limit < 1 or limit > 100:
        raise ValueError("limit must be between 1 and 100")
    metric = metric or _DEFAULT_METRICS[kind]
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        direction = _direction(metric, direction)
        entries = get_analytics_repository().leaderboard(kind, metric, limit, direction, threshold, baseline_run_id, run_ids)
        return {"kind": kind, "metric": metric, "direction": direction, "baseline_run_id": baseline_run_id, "entries": entries, "excluded": []}
    if threshold is not None and not math.isfinite(float(threshold)):
        raise ValueError("threshold must be finite")
    direction = _direction(metric, direction)
    if baseline_run_id and Storage.get_run_status(baseline_run_id) != "completed":
        raise ValueError("baseline run must exist and be completed")
    baseline_values = _values(baseline_run_id, metric) if baseline_run_id else None
    entries = []
    excluded = []
    for run in list_runs(limit=100000):
        if run_ids is not None and run["run_id"] not in run_ids:
            continue
        if run.get("status") != "completed":
            excluded.append({"run_id": run["run_id"], "reason": "run is not completed"})
            continue
        evidence = _score(kind, run, metric, direction, threshold, baseline_values)
        if evidence is None:
            excluded.append({"run_id": run["run_id"], "reason": "insufficient finite metric data"})
            continue
        entries.append({"run_id": run["run_id"], "name": run.get("name"), "status": run.get("status"), **evidence})
    reverse = (direction == "max")
    if kind in {"fastest_convergence", "lowest_gpu_cost", "most_stable_training", "lowest_memory_usage"}:
        reverse = False
    entries.sort(key=lambda item: item["score"], reverse=reverse)
    for rank, entry in enumerate(entries[:limit], 1):
        entry["rank"] = rank
    return {"kind": kind, "metric": metric, "direction": direction, "baseline_run_id": baseline_run_id, "entries": entries[:limit], "excluded": excluded}


def leaderboard_kinds() -> List[str]:
    return sorted(_KINDS)
