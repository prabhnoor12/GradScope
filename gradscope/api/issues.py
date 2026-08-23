from typing import Any

from fastapi import Request

from ..auth import can_access_run
from ..report import list_runs
from ..repositories import get_issue_repository, get_telemetry_repository


def create_issues_router(APIRouter: Any, HTTPException: Any):
    router = APIRouter(prefix="/issues", tags=["issues"])
    issue_repo = get_issue_repository()
    telemetry = get_telemetry_repository()

    def allowed(issue, user):
        if user and user.get("role") == "admin":
            return True
        if not user:
            return False
        for run in issue_repo.issue_runs(issue["issue_id"]):
            scope = telemetry.get_run_scope(run["run_id"])
            if can_access_run(user, scope):
                return True
        return False

    @router.get("")
    async def get_issues(request: Request, limit: int = 100):
        user = getattr(request.state, "user", None)
        if getattr(request.state, "auth_required", False) and user is None:
            raise HTTPException(status_code=401, detail="authentication required")
        if not user:
            return issue_repo.list_issues(limit=limit)
        rows = issue_repo.list_issues_for_user(user["user_id"], limit=limit) if user.get("role") not in {"admin", "global_admin"} else issue_repo.list_issues(limit=limit)
        return rows

    @router.get("/{issue_id}")
    async def get_issue(issue_id: str, request: Request):
        user = getattr(request.state, "user", None)
        if user and user.get("role") not in {"admin", "global_admin"}:
            issue = next((item for item in issue_repo.list_issues_for_user(user["user_id"], limit=1000) if item["issue_id"] == issue_id), None)
        else:
            issue = next((item for item in issue_repo.list_issues(limit=1000) if item["issue_id"] == issue_id), None)
        if issue is None:
            raise HTTPException(status_code=404, detail="issue not found")
        if getattr(request.state, "auth_required", False) and user is None:
            raise HTTPException(status_code=401, detail="authentication required")
        if user and not allowed(issue, user):
            raise HTTPException(status_code=403, detail="forbidden")
        issue["runs"] = issue_repo.issue_runs(issue_id) if user and user.get("role") in {"admin", "global_admin"} else issue_repo.issue_runs_for_user(issue_id, user["user_id"])
        return issue

    return router
