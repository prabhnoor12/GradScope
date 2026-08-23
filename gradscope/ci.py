"""CI-friendly health assertions and annotation rendering."""

from typing import Dict, Iterable, Optional


def critical_alerts(run_id: str, include_high: bool = False):
    from .storage import Storage
    levels = {"critical", "high"} if include_high else {"critical"}
    return [alert for alert in Storage.fetch_alerts(run_id) if alert.get("severity") in levels]


def render_ci_annotation(alert: Dict, provider: str = "github") -> str:
    raw = f"{alert.get('type', 'alert')}: {alert.get('message', '')} (step={alert.get('step')})"
    message = " ".join(str(raw).replace("\r", " ").replace("\n", " ").split())
    provider = provider.lower()
    if provider in {"github", "github-actions"}:
        escaped = message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        return f"::error title=GradScope::{escaped}"
    if provider == "gitlab":
        return f"GradScope::error::{message}"
    if provider == "jenkins":
        return f"[GradScope][ERROR] {message}"
    return f"[GradScope][ERROR] {message}"


def render_ci_annotations(alerts: Iterable[Dict], provider: str = "github") -> str:
    return "\n".join(render_ci_annotation(alert, provider) for alert in alerts)


def health_result(run_id: str, include_high: bool = False) -> Dict:
    alerts = critical_alerts(run_id, include_high=include_high)
    return {"run_id": run_id, "healthy": not alerts, "alerts": alerts, "annotations": render_ci_annotations(alerts)}
