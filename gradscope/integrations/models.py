from dataclasses import dataclass
from typing import Any, Dict

@dataclass(frozen=True)
class IntegrationEvent:
    event_id: str
    event_type: str
    organization_id: str | None
    incident_id: str | None
    run_id: str | None
    payload: Dict[str, Any]
