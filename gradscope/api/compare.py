from typing import Any, List

from ..report import compare_runs
from ..storage import Storage
from ..auth import can_access_run
from fastapi import Request


def create_compare_router(APIRouter: Any):
    from fastapi import Query
    from .schemas import CompareResult

    router = APIRouter(prefix="/compare", tags=["compare"])

    @router.get("/details")
    async def compare_details(request: Request, run_id: List[str] = Query(...)):
        from fastapi import HTTPException
        from ..report import compare_runs_detailed
        user = getattr(request.state, "user", None)
        missing = [rid for rid in run_id if not Storage.run_exists(rid)]
        if missing:
            raise HTTPException(status_code=404, detail="run not found")
        if not (user is None and not getattr(request.state, "auth_required", False)) and any(not can_access_run(user, Storage.get_run_scope(rid)) for rid in run_id):
            raise HTTPException(status_code=403, detail="forbidden")
        try:
            return compare_runs_detailed(run_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @router.get("", response_model=CompareResult)
    async def compare(request: Request, run_id: List[str] = Query(...)):
        missing = [rid for rid in run_id if not Storage.run_exists(rid)]
        if missing:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="run not found")
        user = getattr(request.state, "user", None)
        if not (user is None and not getattr(request.state, "auth_required", False)) and any(not can_access_run(user, Storage.get_run_scope(rid)) for rid in run_id):
            from fastapi import HTTPException
            raise HTTPException(status_code=403, detail="forbidden")
        return compare_runs(run_id)

    return router
