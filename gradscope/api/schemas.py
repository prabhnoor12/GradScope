from typing import Any, Dict, List, Optional, Tuple, Union
from pydantic import BaseModel


class Run(BaseModel):
    run_id: str
    ts: int
    framework: Optional[str] = None
    config: Dict[str, Any]
    env: Dict[str, Any]
    name: Optional[str] = None
    tags: Dict[str, Any] = {}
    status: Optional[str] = None
    owner_id: Optional[str] = None
    failure_context: Optional[Dict[str, Any]] = None
    org_id: Optional[str] = None
    team_id: Optional[str] = None
    project_id: Optional[str] = None


class Alert(BaseModel):
    step: int
    epoch: Optional[int] = None
    type: str
    message: str
    severity: str
    evidence: Dict[str, Any] = {}
    confidence: Optional[float] = None
    dedupe_key: Optional[str] = None


class RunSummary(BaseModel):
    run_id: str
    last_step: Optional[int] = None
    last_epoch: Optional[int] = None
    alert_counts: Dict[str, int]
    top_drift: List[Union[Tuple[str, float], List[Any]]]
    hot_layers: List[Union[Tuple[str, float], List[Any]]]
    status: Optional[str] = None


class MetricPoint(BaseModel):
    step: int
    epoch: Optional[int] = None
    value: float


class GradPoint(BaseModel):
    epoch: int
    norm: float


class Issue(BaseModel):
    type: str
    count: int


class Diagnostics(BaseModel):
    run_id: str
    ok: bool
    issues: List[Issue]
    summary: RunSummary
    recommendations: List[str]


class InterventionCreate(BaseModel):
    action_id: str
    change: str
    cause_code: Optional[str] = None
    notes: Optional[str] = None


class InterventionComplete(BaseModel):
    notes: Optional[str] = None
    followup_run_id: Optional[str] = None


class IncidentResolution(BaseModel):
    resolution: Optional[str] = None


class TimelineEvent(BaseModel):
    id: int
    ts_ns: int
    step: Optional[int] = None
    epoch: Optional[int] = None
    event_type: str
    severity: str
    message: Optional[str] = None
    payload: Dict[str, Any] = {}


class CompareResult(BaseModel):
    runs: List[RunSummary]
    alert_matrix: Dict[str, Dict[str, int]]


class UserCreate(BaseModel):
    username: str
    role: str = "viewer"


class ServiceAccountCreate(BaseModel):
    name: str
    scopes: List[str]
    org_id: Optional[str] = None
    expires_at: Optional[int] = None


class InvitationAccept(BaseModel):
    token: str


class InvitationCreate(BaseModel):
    email: str
    role: str = "viewer"
    team_id: Optional[str] = None
    project_id: Optional[str] = None
    expires_at: Optional[int] = None


class InvitationClaim(BaseModel):
    token: str
    username: str


class OrganizationCreate(BaseModel):
    name: str
    slug: str


class TeamCreate(BaseModel):
    name: str
    slug: str


class ProjectCreate(BaseModel):
    name: str
    slug: str
    team_id: Optional[str] = None


class MembershipCreate(BaseModel):
    user_id: str
    role: str = "viewer"
    team_id: Optional[str] = None
    project_id: Optional[str] = None
    status: str = "active"
