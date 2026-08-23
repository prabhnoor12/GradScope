from typing import Any, List, Optional
from fastapi import Request, Body

from ..report import list_runs, run_summary, grad_history, metric_history, quick_diagnostics
from ..storage import Storage
from ..auth import can_access_run
from ..repositories import get_telemetry_repository


def create_runs_router(APIRouter: Any, HTTPException: Any):
    from .schemas import Run, RunSummary, Alert, MetricPoint, GradPoint, Diagnostics, TimelineEvent, InterventionCreate, InterventionComplete, IncidentResolution

    router = APIRouter(prefix="/runs", tags=["runs"])
    telemetry = get_telemetry_repository()
    from ..repositories import get_intervention_repository
    interventions = get_intervention_repository()

    def require_run(run_id: str, request: Request):
        user = getattr(request.state, "user", None)
        if not Storage.run_exists(run_id):
            raise HTTPException(status_code=404, detail="run not found")
        if not (user is None and not getattr(request.state, "auth_required", False)) and not can_access_run(user, Storage.get_run_scope(run_id)):
            from ..audit import record
            record("authorization.denied", actor_id=user.get("user_id") if user else None, resource_type="run", resource_id=run_id, organization_id=Storage.get_run_scope(run_id).get("org_id") if Storage.get_run_scope(run_id) else None, metadata={"permission": "runs:read"}, ip_address=request.client.host if request.client else None, user_agent=request.headers.get("user-agent"))
            raise HTTPException(status_code=403, detail="forbidden")

    @router.get("", response_model=List[Run])
    async def get_runs(
        request: Request,
        limit: int = 50,
        git: Optional[str] = None,
        git_branch: Optional[str] = None,
        git_dirty: Optional[bool] = None,
    ):
        user = getattr(request.state, "user", None)
        is_admin = user and user.get("role") in {"admin", "global_admin"}
        runs = list_runs(limit=limit, user_id=None if is_admin else (user or {}).get("user_id"))
        if git is not None:
            runs = [r for r in runs if r.get("env", {}).get("git") == git]
        if git_branch is not None:
            runs = [r for r in runs if r.get("env", {}).get("git_branch") == git_branch]
        if git_dirty is not None:
            runs = [r for r in runs if bool(r.get("env", {}).get("git_dirty")) is git_dirty]
        return runs

    @router.get("/{run_id}", response_model=Run)
    async def get_run(run_id: str, request: Request):
        require_run(run_id, request)
        runs = list_runs(limit=1000, include_failure_context=True)
        for r in runs:
            if r["run_id"] == run_id:
                return r
        raise HTTPException(status_code=404, detail="run not found")

    @router.get("/{run_id}/summary", response_model=RunSummary)
    async def get_summary(run_id: str, request: Request):
        require_run(run_id, request)
        return run_summary(run_id)

    @router.get("/{run_id}/alerts", response_model=List[Alert])
    async def get_alerts(run_id: str, request: Request):
        require_run(run_id, request)
        return telemetry.fetch_alerts(run_id)

    @router.get("/{run_id}/metrics/{name}", response_model=List[MetricPoint])
    async def get_metric_history(run_id: str, name: str, request: Request):
        require_run(run_id, request)
        return telemetry.metric_history(run_id, name)

    @router.get("/{run_id}/grads/{name}", response_model=List[GradPoint])
    async def get_grad_history(run_id: str, name: str, request: Request):
        require_run(run_id, request)
        return telemetry.grad_history(run_id, name)

    @router.get("/{run_id}/diagnostics", response_model=Diagnostics)
    async def get_diagnostics(run_id: str, request: Request):
        require_run(run_id, request)
        return quick_diagnostics(run_id)

    @router.get("/{run_id}/health")
    async def get_health(run_id: str, request: Request):
        require_run(run_id, request)
        from ..health import training_health
        try:
            return training_health(run_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="run not found")

    @router.get("/{run_id}/root-cause")
    async def get_root_cause(run_id: str, request: Request):
        require_run(run_id, request)
        from ..root_cause import root_cause_summary
        try:
            return root_cause_summary(run_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="run not found")

    @router.get("/{run_id}/remediation-plan")
    async def get_remediation_plan(run_id: str, request: Request):
        require_run(run_id, request)
        from ..remediation import remediation_plan
        try:
            return remediation_plan(run_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="run not found")

    @router.post("/{run_id}/interventions")
    async def create_intervention(run_id: str, body: InterventionCreate, request: Request):
        user = getattr(request.state, "user", None)
        require_run(run_id, request)
        from ..health import training_health
        import uuid
        baseline = training_health(run_id)
        intervention_id = "int_" + uuid.uuid4().hex[:20]
        interventions.create(intervention_id, run_id, body.cause_code, body.action_id, body.change, user.get("user_id") if user else "anonymous", baseline["score"], body.notes)
        from ..audit import record
        record("intervention.created", actor_id=user.get("user_id") if user else None, resource_type="intervention", resource_id=intervention_id, organization_id=Storage.get_run_scope(run_id).get("org_id") if Storage.get_run_scope(run_id) else None, metadata={"action_id": body.action_id, "baseline_score": baseline["score"]})
        return {**interventions.get(intervention_id), "baseline_health": baseline}

    @router.get("/{run_id}/interventions")
    async def list_interventions(run_id: str, request: Request):
        require_run(run_id, request)
        return interventions.list(run_id)

    @router.post("/{run_id}/interventions/{intervention_id}/complete")
    async def complete_intervention(run_id: str, intervention_id: str, body: InterventionComplete, request: Request):
        user = getattr(request.state, "user", None)
        require_run(run_id, request)
        intervention = interventions.get(intervention_id)
        if not intervention or intervention["run_id"] != run_id:
            raise HTTPException(status_code=404, detail="intervention not found")
        if intervention["completed_at"] is not None:
            raise HTTPException(status_code=409, detail="intervention already completed")
        from ..health import training_health
        followup_run_id = body.followup_run_id or run_id
        if followup_run_id != run_id:
            require_run(followup_run_id, request)
        followup = training_health(followup_run_id)
        delta = followup["score"] - intervention["baseline_score"]
        outcome = "improved" if delta >= 10 else "worsened" if delta <= -10 else "unchanged"
        if not interventions.complete(intervention_id, followup["score"], outcome, body.notes, followup_run_id):
            raise HTTPException(status_code=409, detail="intervention was completed concurrently")
        from ..audit import record
        record("intervention.completed", actor_id=user.get("user_id") if user else None, resource_type="intervention", resource_id=intervention_id, metadata={"outcome": outcome, "score_delta": delta, "followup_run_id": followup_run_id})
        return {**interventions.get(intervention_id), "followup_health": followup, "score_delta": delta, "followup_run_id": followup_run_id}

    @router.get("/{run_id}/timeline", response_model=List[TimelineEvent])
    async def get_timeline(run_id: str, request: Request, limit: int = 500):
        require_run(run_id, request)
        return telemetry.fetch_events(run_id, limit=max(1, min(limit, 5000)))

    @router.get("/{run_id}/incident-timeline")
    async def get_incident_timeline(run_id: str, request: Request, limit: int = 500,
                                    focus_step: Optional[int] = None, context_steps: int = 50):
        require_run(run_id, request)
        from ..incidents import incident_timeline
        return incident_timeline(run_id, limit=limit, focus_step=focus_step, context_steps=context_steps)

    @router.get("/{run_id}/incidents")
    async def get_incidents(run_id: str, request: Request):
        require_run(run_id, request)
        return Storage.list_incidents(run_id)

    async def change_incident(run_id: str, incident_id: str, status: str, request: Request, resolution: Optional[str] = None):
        user = getattr(request.state, "user", None)
        require_run(run_id, request)
        incident = next((item for item in Storage.list_incidents(run_id) if item["incident_id"] == incident_id), None)
        if not incident:
            raise HTTPException(status_code=404, detail="incident not found")
        actor_id = (user or {}).get("user_id") or "anonymous"
        try:
            changed = Storage.update_incident_status(incident_id, status, actor_id, resolution)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not changed:
            raise HTTPException(status_code=409, detail="invalid incident state transition")
        from ..audit import record
        record(f"incident.{status}", actor_id=user.get("user_id") if user else None, resource_type="incident", resource_id=incident_id, organization_id=Storage.get_run_scope(run_id).get("org_id") if Storage.get_run_scope(run_id) else None, metadata={"run_id": run_id, "resolution": resolution} if resolution else {"run_id": run_id})
        try:
            from ..integrations import enqueue_event
            scope=Storage.get_run_scope(run_id) or {}; enqueue_event(f"incident.{status}",scope.get("org_id"),{"event_type":f"incident.{status}","incident_id":incident_id,"run_id":run_id,"severity":incident.get("severity"),"status":status},incident_id,run_id)
        except Exception:
            pass
        return next(item for item in Storage.list_incidents(run_id) if item["incident_id"] == incident_id)

    @router.post("/{run_id}/incidents/{incident_id}/acknowledge")
    async def acknowledge_incident(run_id: str, incident_id: str, request: Request):
        return await change_incident(run_id, incident_id, "acknowledged", request)

    @router.post("/{run_id}/incidents/{incident_id}/start")
    async def start_incident(run_id: str, incident_id: str, request: Request):
        return await change_incident(run_id, incident_id, "in_progress", request)

    @router.post("/{run_id}/incidents/{incident_id}/resolve")
    async def resolve_incident(run_id: str, incident_id: str, body: IncidentResolution, request: Request):
        return await change_incident(run_id, incident_id, "resolved", request, body.resolution)

    @router.post("/{run_id}/incidents/{incident_id}/dismiss")
    async def dismiss_incident(run_id: str, incident_id: str, body: IncidentResolution, request: Request):
        return await change_incident(run_id, incident_id, "dismissed", request, body.resolution)

    @router.get("/{run_id}/incidents/{incident_id}/report")
    async def incident_report(run_id: str, incident_id: str, request: Request):
        require_run(run_id, request)
        incident = next((i for i in Storage.list_incidents(run_id) if i["incident_id"] == incident_id), None)
        if not incident: raise HTTPException(status_code=404, detail="incident not found")
        from ..health import training_health
        from ..root_cause import root_cause_summary
        from ..remediation import remediation_plan
        return {"incident":incident,"workflow":{"history":Storage.list_incident_history(incident_id),"comments":Storage.list_incident_comments(incident_id)},"health":training_health(run_id),"root_cause":root_cause_summary(run_id),"remediation":remediation_plan(run_id)}

    @router.get("/{run_id}/incidents/{incident_id}/workflow")
    async def incident_workflow(run_id: str, incident_id: str, request: Request):
        require_run(run_id, request); incident = next((i for i in Storage.list_incidents(run_id) if i["incident_id"] == incident_id), None)
        if not incident: raise HTTPException(status_code=404, detail="incident not found")
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_incident_workflow_repository
            repo=get_incident_workflow_repository(); repo.ensure_sla(incident_id,incident["severity"],incident["created_at"]); return {"incident":incident,"history":repo.history(incident_id),"comments":repo.comments(incident_id),"links":repo.links(incident_id),"sla":repo.sla(incident_id),"review":repo.review(incident_id)}
        Storage.ensure_incident_sla(incident_id,incident["severity"],incident["created_at"]); return {"incident": incident, "history": Storage.list_incident_history(incident_id), "comments": Storage.list_incident_comments(incident_id), "sla": Storage.incident_sla(incident_id), "review": Storage.get_incident_review(incident_id)}

    @router.post("/{run_id}/incidents/{incident_id}/escalate")
    async def escalate_incident(run_id: str, incident_id: str, request: Request):
        require_run(run_id,request); incident=next((i for i in Storage.list_incidents(run_id) if i["incident_id"]==incident_id),None)
        if not incident: raise HTTPException(status_code=404,detail="incident not found")
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_incident_workflow_repository; repo=get_incident_workflow_repository(); repo.ensure_sla(incident_id,incident["severity"],incident["created_at"]); changed=repo.escalate(incident_id); return {"escalated":changed,"sla":repo.sla(incident_id)}
        Storage.ensure_incident_sla(incident_id,incident["severity"],incident["created_at"]); return {"escalated":Storage.escalate_incident(incident_id),"sla":Storage.incident_sla(incident_id)}

    @router.post("/{run_id}/incidents/{incident_id}/review")
    async def save_review(run_id: str, incident_id: str, body: dict = Body(...), request: Request = None):
        user=require_authenticated(request); require_run(run_id,request); required=("impact","root_cause","corrective_actions")
        if any(not str(body.get(k) or "").strip() for k in required): raise HTTPException(status_code=400,detail="impact, root_cause, and corrective_actions are required")
        args=(incident_id,user["user_id"],str(body["impact"]).strip(),str(body["root_cause"]).strip(),str(body["corrective_actions"]).strip(),str(body.get("followup") or "").strip() or None)
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_incident_workflow_repository; return get_incident_workflow_repository().save_review(*args)
        return Storage.save_incident_review(*args)

    @router.post("/{run_id}/incidents/{incident_id}/comments")
    async def incident_comment(run_id: str, incident_id: str, body: dict = Body(...), request: Request = None):
        user=getattr(request.state,"user",None); require_run(run_id,request); text=str(body.get("body") or "").strip()
        if not text or len(text)>10000: raise HTTPException(status_code=400,detail="comment body is required")
        actor=user.get("user_id") if user else "anonymous"
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_incident_workflow_repository
            return get_incident_workflow_repository().add_comment(incident_id,actor,text)
        return Storage.add_incident_comment(incident_id,actor,text)

    @router.post("/{run_id}/incidents/{incident_id}/assign")
    async def incident_assign(run_id: str, incident_id: str, body: dict = Body(...), request: Request = None):
        user=require_authenticated(request); require_run(run_id,request)
        if __import__("os").environ.get("GRADSCOPE_DB_BACKEND","sqlite").lower()=="postgres":
            from ..repositories import get_incident_workflow_repository
            get_incident_workflow_repository().assign(incident_id,body.get("owner_id"),body.get("watcher_id"),user["user_id"])
        else: Storage.set_incident_assignment(incident_id,body.get("owner_id"),body.get("watcher_id"),user["user_id"])
        return {"updated":True}

    @router.get("/{run_id}/performance")
    async def get_performance(run_id: str, request: Request):
        require_run(run_id, request)
        # Process-local trackers are available while a run is attached. The
        # storage metrics remain useful after close, so return both explicitly.
        from ..performance import PerformanceTracker
        tracker = PerformanceTracker.for_run(run_id)
        if tracker is not None:
            return tracker.snapshot()
        events = telemetry.fetch_events(run_id, limit=5000)
        for event in reversed(events):
            if event["event_type"] == "performance_summary":
                return event["payload"]
        return PerformanceTracker.storage_only_report()

    @router.get("/{run_id}/export")
    async def export_run_data(run_id: str, request: Request):
        require_run(run_id, request)
        from ..export import export_run
        result = export_run(run_id)
        from ..audit import record
        user = request.state.user
        record("run.exported", actor_id=user.get("user_id") if user else None, resource_type="run", resource_id=run_id, organization_id=Storage.get_run_scope(run_id).get("org_id") if Storage.get_run_scope(run_id) else None)
        return result

    return router
