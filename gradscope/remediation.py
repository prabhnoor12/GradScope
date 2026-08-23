"""Evidence-linked, advisory remediation plans for training incidents."""

from __future__ import annotations

from typing import Any, Dict, List

from .root_cause import root_cause_summary


_ACTION_MAP = {
    "numerical_instability": [
        ("check_numeric_inputs", "Check loss inputs and preprocessing for NaN/Inf values.", "low", "No new NaN/Inf alerts in the next 100 steps."),
        ("inspect_mixed_precision", "Inspect loss scaling and mixed-precision overflow handling.", "medium", "Loss and gradients remain finite across the next validation window."),
    ],
    "gradient_explosion": [
        ("enable_gradient_clipping", "Enable gradient clipping, starting with a max norm of 1.0.", "low", "Gradient norms remain below the clipping threshold without loss divergence."),
        ("reduce_learning_rate", "Reduce the learning rate by 30–50% and compare against the last stable checkpoint.", "medium", "Loss volatility decreases and no new explosion alerts occur."),
    ],
    "vanishing_gradient": [
        ("inspect_activation_saturation", "Inspect activation saturation and normalization statistics in affected layers.", "low", "Affected-layer gradient norms recover above the configured vanishing threshold."),
        ("review_warmup", "Review initialization and learning-rate warmup for the affected network depth.", "medium", "Gradient norms become stable across multiple epochs."),
    ],
    "loss_divergence": [
        ("review_learning_rate_schedule", "Inspect the learning-rate schedule and recent optimizer changes.", "low", "Loss stops rising over the next stable observation window."),
        ("inspect_recent_batches", "Compare recent batches against the last stable training window.", "low", "No anomalous batch-level metrics are found or the divergence disappears."),
    ],
    "optimization_plateau": [
        ("review_schedule", "Review learning-rate decay, regularization, and checkpoint selection.", "low", "Validation progress resumes or the plateau is explained by the target threshold."),
        ("compare_capacity", "Compare the run against a known-good capacity or optimizer configuration.", "medium", "The comparison identifies a measurable improvement or a justified stopping point."),
    ],
}

_ACTION_SAFETY = {
    "check_numeric_inputs": {"prerequisites": ["Preserve the failing run and its input/config metadata."], "stop_condition": "Stop if NaN/Inf appears earlier or in a new metric.", "rollback": "Revert preprocessing or loss-input changes and compare with the last stable checkpoint."},
    "inspect_mixed_precision": {"prerequisites": ["Record current precision, scaler, and overflow settings."], "stop_condition": "Stop if overflow frequency increases or loss becomes non-finite.", "rollback": "Restore the previous precision and loss-scaling configuration."},
    "enable_gradient_clipping": {"prerequisites": ["Record the unclipped gradient norm for comparison."], "stop_condition": "Stop if clipping activates on most steps or validation quality drops.", "rollback": "Disable clipping and restore the last stable checkpoint."},
    "reduce_learning_rate": {"prerequisites": ["Save the current optimizer and scheduler configuration."], "stop_condition": "Stop if loss continues rising for 25 consecutive steps.", "rollback": "Restore the previous learning rate only with a known-good checkpoint."},
    "inspect_activation_saturation": {"prerequisites": ["Capture activation statistics for the affected layers."], "stop_condition": "Stop if saturation spreads to additional layers.", "rollback": "Revert activation or normalization changes."},
    "review_warmup": {"prerequisites": ["Record initialization and scheduler settings."], "stop_condition": "Stop if gradient norms remain below threshold after the warmup window.", "rollback": "Return to the last known-good initialization and scheduler."},
    "review_learning_rate_schedule": {"prerequisites": ["Export the effective learning rate by step."], "stop_condition": "Stop if loss volatility increases after the schedule change.", "rollback": "Restore the previous scheduler configuration."},
    "inspect_recent_batches": {"prerequisites": ["Retain identifiers and summary statistics for the last stable batches."], "stop_condition": "Stop if anomalous batches continue after filtering or correction.", "rollback": "Restore the original data pipeline and quarantine suspect data."},
    "review_schedule": {"prerequisites": ["Record the baseline metric and checkpoint selection rule."], "stop_condition": "Stop if validation quality regresses beyond the agreed tolerance.", "rollback": "Restore the previous schedule and best stable checkpoint."},
    "compare_capacity": {"prerequisites": ["Select a reproducible known-good baseline run."], "stop_condition": "Stop if the comparison is not controlled for data and budget.", "rollback": "Keep the current configuration and record the comparison as inconclusive."},
    "collect_more_evidence": {"prerequisites": ["Enable metric, gradient, and timeline capture for the next run."], "stop_condition": "Stop changing configuration until evidence is available.", "rollback": "No configuration change is made."},
}


def remediation_plan(run_id: str) -> Dict[str, Any]:
    """Return prioritized actions; this function never mutates training state."""
    summary = root_cause_summary(run_id)
    primary = summary.get("primary")
    actions: List[Dict[str, Any]] = []
    if primary:
        for priority, (code, recommendation, risk, verification) in enumerate(_ACTION_MAP.get(primary["code"], []), 1):
            safety = _ACTION_SAFETY.get(code, {})
            actions.append({"action_id": code, "priority": priority, "recommendation": recommendation,
                            "risk": risk, "expected_outcome": verification,
                            "evidence": primary.get("evidence", []),
                            "cause_code": primary["code"], "prerequisites": safety.get("prerequisites", []),
                            "stop_condition": safety.get("stop_condition"), "rollback": safety.get("rollback"),
                            "validation": {"health_endpoint": f"/runs/{run_id}/health", "root_cause_endpoint": f"/runs/{run_id}/root-cause"}})
    else:
        actions.append({"action_id": "collect_more_evidence", "priority": 1,
                        "recommendation": "Collect more finite metrics and inspect the incident timeline before changing training configuration.",
                        "risk": "low", "expected_outcome": "A future incident has enough evidence for a confident diagnosis.",
                        "evidence": [], "cause_code": None, **_ACTION_SAFETY["collect_more_evidence"],
                        "validation": {"health_endpoint": f"/runs/{run_id}/health", "root_cause_endpoint": f"/runs/{run_id}/root-cause"}})
    return {"run_id": run_id, "plan_status": "advisory", "cause": primary,
            "actions": actions, "confidence": summary["confidence"],
            "limitations": summary.get("limitations", []),
            "plan_quality": "strong" if primary and summary["confidence"] >= 0.75 else "moderate" if primary else "weak",
            "execution_order": [action["action_id"] for action in actions],
            "plan_version": 2}
