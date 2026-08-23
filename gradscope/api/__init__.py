from typing import Any


def include_routes(app: Any, APIRouter: Any, HTTPException: Any):
    from .runs import create_runs_router
    from .compare import create_compare_router
    from .auth import create_auth_router
    from .organizations import create_organizations_router
    from .leaderboards import create_leaderboards_router
    from .issues import create_issues_router
    from .enterprise_identity import create_enterprise_identity_router
    from .security import create_security_router
    from .integrations import create_integrations_router
    from .events import create_events_router
    from .datasets import create_datasets_router

    runs_router = create_runs_router(APIRouter, HTTPException)
    compare_router = create_compare_router(APIRouter)
    app.include_router(runs_router)
    app.include_router(compare_router)
    app.include_router(create_auth_router(APIRouter, HTTPException))
    app.include_router(create_organizations_router(APIRouter, HTTPException))
    app.include_router(create_leaderboards_router(APIRouter, HTTPException))
    app.include_router(create_issues_router(APIRouter, HTTPException))
    app.include_router(create_enterprise_identity_router(APIRouter, HTTPException))
    app.include_router(create_security_router(APIRouter, HTTPException))
    app.include_router(create_integrations_router(APIRouter, HTTPException))
    app.include_router(create_events_router(APIRouter, HTTPException))
    app.include_router(create_datasets_router(APIRouter, HTTPException))

