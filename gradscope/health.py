"""Explainable training-health scoring built from persisted run evidence."""

from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List

from .storage import Storage


def _factor(name: str, impact: int, explanation: str) -> Dict[str, Any]:
    return {"name": name, "impact": impact, "explanation": explanation}


def training_health(run_id: str) -> Dict[str, Any]:
    """Return a deterministic, bounded score with evidence and next actions.

    The score is intentionally explainable: every deduction is represented in
    ``factors`` and no single noisy alert can reduce the score without a cap.
    ``confidence`` communicates when a run has too little telemetry to justify
    a strong conclusion.
    """
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        return get_analytics_repository().training_health(run_id)
    status = Storage.get_run_status(run_id)
    if status is None:
        raise ValueError("run not found")
    score = 100.0
    factors: List[Dict[str, Any]] = []
    recommendations: List[str] = []
    alerts = Storage.fetch_alerts(run_id)
    severity_penalty = {"critical": 35, "high": 15, "warning": 8, "info": 1}
    last_alert_step = max((int(a.get("step") or 0) for a in alerts), default=0)
    for severity in ("critical", "high", "warning"):
        count = sum(1 for alert in alerts if alert.get("severity") == severity)
        if count:
            recent = sum(1 for alert in alerts if alert.get("severity") == severity and int(alert.get("step") or 0) >= last_alert_step - 100)
            recent_bonus = 1.25 if recent else 0.75
            impact = min(70 if severity == "critical" else 30, int(round(count * severity_penalty[severity] * recent_bonus)))
            score -= impact
            factors.append(_factor(f"{severity}_alerts", -impact, f"{count} {severity} alert(s), {recent} in the latest 100 steps"))
    if status in {"failed", "cancelled"}:
        score -= 25
        factors.append(_factor("run_status", -25, f"run ended with status {status}"))

    metric_samples = []
    metric_series = []
    for name in ("loss", "train_loss", "val_loss"):
        try:
            rows = Storage.fetch_metrics(run_id, name, limit=100)
        except Exception:
            rows = []
        values = [float(row[2]) for row in sorted(rows, key=lambda row: (row[0] is None, row[0])) if row[2] is not None and math.isfinite(float(row[2]))]
        metric_samples.extend(values)
        metric_series.extend(values)
    if len(metric_samples) >= 4:
        mean = statistics.fmean(metric_samples)
        volatility = statistics.pstdev(metric_samples) / max(abs(mean), 1e-12)
        if volatility > 0.5:
            score -= 15
            factors.append(_factor("metric_volatility", -15, f"loss volatility is high (CV {volatility:.2f})"))
            recommendations.append("Inspect the last stable window and consider lowering the learning rate.")
        elif volatility > 0.2:
            score -= 8
            factors.append(_factor("metric_volatility", -8, f"loss volatility is elevated (CV {volatility:.2f})"))
        if len(metric_series) >= 6:
            window = max(2, len(metric_series) // 4)
            early = statistics.fmean(metric_series[:window])
            late = statistics.fmean(metric_series[-window:])
            change = (late - early) / max(abs(early), 1e-12)
            if change > 0.10:
                score -= 12
                factors.append(_factor("loss_trend", -12, f"loss increased {change:.0%} from the early to latest window"))
                recommendations.append("Inspect the learning-rate schedule and recent data batches for divergence.")
            elif change < -0.10:
                factors.append(_factor("loss_trend", 0, f"loss improved {-change:.0%} from the early to latest window"))
    alert_types = {alert.get("type") for alert in alerts}
    if "explode_gradient" in alert_types or "failure_attribution" in alert_types:
        recommendations.append("Inspect the affected layers and consider gradient clipping or a smaller learning rate.")
    if {"metric_nan", "metric_inf"} & alert_types:
        recommendations.append("Check numerical stability, mixed precision, loss inputs, and data preprocessing.")
    if "vanish_gradient" in alert_types:
        recommendations.append("Inspect activation saturation and learning-rate warmup for vanishing gradients.")
    score = max(0, min(100, int(round(score))))
    level = "healthy" if score >= 85 else "degraded" if score >= 60 else "critical"
    confidence = min(1.0, 0.35 + min(len(metric_samples), 100) / 200 + min(len(alerts), 10) / 50)
    if not metric_samples and not alerts:
        confidence = 0.25
    return {"run_id": run_id, "score": score, "level": level, "run_status": status,
            "factors": factors, "recommendations": list(dict.fromkeys(recommendations)),
            "alert_count": len(alerts), "sample_count": len(metric_samples),
            "confidence": round(confidence, 2), "score_version": 2}
