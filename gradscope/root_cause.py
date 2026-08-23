"""Evidence-ranked root-cause summaries for training incidents."""

from __future__ import annotations

from typing import Any, Dict, List

from .health import training_health
from .incidents import incident_timeline
from .storage import Storage


def _hypothesis(code: str, title: str, confidence: float, evidence: List[Dict[str, Any]], action: str) -> Dict[str, Any]:
    return {"code": code, "title": title, "confidence": round(min(1.0, max(0.0, confidence)), 2),
            "evidence": evidence, "recommended_action": action}


def root_cause_summary(run_id: str) -> Dict[str, Any]:
    """Rank likely causes without claiming certainty beyond persisted evidence."""
    if __import__("os").environ.get("GRADSCOPE_DB_BACKEND", "sqlite").lower() == "postgres":
        from .repositories import get_analytics_repository
        return get_analytics_repository().root_cause(run_id)
    if Storage.get_run_status(run_id) is None:
        raise ValueError("run not found")
    alerts = Storage.fetch_alerts(run_id)
    health = training_health(run_id)
    timeline = incident_timeline(run_id, limit=1000)
    by_type: Dict[str, List[Dict[str, Any]]] = {}
    for alert in alerts:
        by_type.setdefault(alert.get("type", "unknown"), []).append(alert)
    candidates: List[Dict[str, Any]] = []
    if by_type.get("metric_nan") or by_type.get("metric_inf"):
        source = by_type.get("metric_nan", []) + by_type.get("metric_inf", [])
        candidates.append(_hypothesis("numerical_instability", "Numerical instability or overflow", .92,
            [{"type": a.get("type"), "step": a.get("step"), "message": a.get("message"), "evidence": a.get("evidence", {})} for a in source[:5]],
            "Check mixed precision, loss inputs, data preprocessing, and NaN/Inf propagation."))
    if by_type.get("explode_gradient"):
        candidates.append(_hypothesis("gradient_explosion", "Exploding gradients", .88,
            [{"type": "explode_gradient", "step": a.get("step"), "evidence": a.get("evidence", {})} for a in by_type["explode_gradient"][:5]],
            "Inspect the affected layers; reduce the learning rate or enable gradient clipping."))
    if by_type.get("vanish_gradient"):
        candidates.append(_hypothesis("vanishing_gradient", "Vanishing gradients", .82,
            [{"type": "vanish_gradient", "step": a.get("step"), "evidence": a.get("evidence", {})} for a in by_type["vanish_gradient"][:5]],
            "Inspect activation saturation, initialization, network depth, and learning-rate warmup."))
    factor = next((item for item in health["factors"] if item["name"] == "loss_trend" and item["impact"] < 0), None)
    if factor:
        candidates.append(_hypothesis("loss_divergence", "Loss is diverging", .68,
            [{"type": "health_factor", "name": factor["name"], "impact": factor["impact"], "explanation": factor["explanation"]}],
            "Inspect the learning-rate schedule and recent data batches for a distribution or optimization change."))
    if by_type.get("metric_plateau"):
        candidates.append(_hypothesis("optimization_plateau", "Optimization has plateaued", .64,
            [{"type": "metric_plateau", "step": a.get("step"), "evidence": a.get("evidence", {})} for a in by_type["metric_plateau"][:5]],
            "Review the learning-rate schedule, regularization, and model capacity."))
    candidates.sort(key=lambda item: (-item["confidence"], item["code"]))
    alert_steps = [int(alert.get("step")) for alert in alerts if alert.get("step") is not None]
    signal_types = {item.get("event_type") for item in timeline}
    health_signals = [factor["name"] for factor in health["factors"]]
    for candidate in candidates:
        related = [alert for alert in alerts if (
            (candidate["code"] == "numerical_instability" and alert.get("type") in {"metric_nan", "metric_inf"}) or
            (candidate["code"] == "gradient_explosion" and alert.get("type") == "explode_gradient") or
            (candidate["code"] == "vanishing_gradient" and alert.get("type") == "vanish_gradient") or
            (candidate["code"] == "optimization_plateau" and alert.get("type") == "metric_plateau")
        )]
        count = len(related)
        if count > 1:
            candidate["confidence"] = round(min(0.98, candidate["confidence"] + min(0.06, (count - 1) * 0.02)), 2)
        candidate["occurrence_count"] = count
        candidate["first_step"] = min((a.get("step") for a in related if a.get("step") is not None), default=None)
        candidate["last_step"] = max((a.get("step") for a in related if a.get("step") is not None), default=None)
        candidate["supporting_signals"] = [signal for signal in health_signals if signal in {"metric_volatility", "loss_trend"}]
        candidate["temporal_context"] = "timeline corroborates alert sequence" if candidate["code"] in signal_types or any(item.get("event_type") == "alert" for item in timeline) else "alert evidence only"
    primary = candidates[0] if candidates else None
    limitations = []
    if not alerts:
        limitations.append("No persisted alerts were available for causal analysis.")
    if not health["sample_count"]:
        limitations.append("No finite loss samples were available to corroborate the diagnosis.")
    if primary is None:
        conclusion = "Insufficient evidence to identify a root cause."
        overall_confidence = min(0.35, health["confidence"])
    else:
        conclusion = f"Most likely cause: {primary['title']}."
        overall_confidence = min(primary["confidence"], health["confidence"] + 0.25)
    return {"run_id": run_id, "conclusion": conclusion, "primary": primary,
            "alternatives": candidates[1:3], "confidence": round(overall_confidence, 2),
            "health_score": health["score"], "evidence_alert_count": len(alerts),
            "evidence_quality": "strong" if primary and primary["confidence"] >= 0.8 else "moderate" if primary else "weak",
            "limitations": limitations, "summary_version": 2}
