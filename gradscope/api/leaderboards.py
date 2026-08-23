from typing import Any, Optional

from fastapi import Request

from ..leaderboard import leaderboard, leaderboard_kinds
from ..report import list_runs
from ..auth import can_access_run


def create_leaderboards_router(APIRouter: Any, HTTPException: Any):
    router = APIRouter(prefix="/leaderboards", tags=["leaderboards"])

    @router.get("/kinds")
    async def kinds():
        return {"kinds": leaderboard_kinds()}

    @router.get("")
    async def get_leaderboard(request: Request, kind: str = "best_validation_score", metric: Optional[str] = None, limit: int = 10, direction: Optional[str] = None, threshold: Optional[float] = None, baseline: Optional[str] = None):
        user = getattr(request.state, "user", None)
        # Leaderboards must not leak another tenant's runs. The existing list
        # endpoint applies the same ownership/scope policy before aggregation.
        if getattr(request.state, "auth_required", False) and user is None:
            raise HTTPException(status_code=401, detail="authentication required")
        allowed_ids = None
        if user and user.get("role") != "admin":
            allowed_ids = {run["run_id"] for run in list_runs(limit=100000, user_id=user["user_id"])}
            if baseline and baseline not in allowed_ids:
                raise HTTPException(status_code=403, detail="forbidden baseline run")
        try:
            result = leaderboard(kind, metric, limit, direction, threshold, baseline, run_ids=allowed_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return result

    return router
