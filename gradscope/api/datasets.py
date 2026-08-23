"""Dataset registry and Git-like commit APIs."""
from typing import Any, Dict, Optional

def create_datasets_router(APIRouter: Any, HTTPException: Any):
    from fastapi import Request
    from ..repositories import get_dataset_repository
    from ..authorization.dependencies import require_org_permission
    from ..audit import record
    router=APIRouter(prefix="/datasets", tags=["datasets"])

    @router.post("/organizations/{org_id}/projects/{project_id}")
    async def create_dataset(org_id: str, project_id: str, request: Request, body: Dict[str, Any]):
        actor=require_org_permission(request, org_id, "datasets:create", project_id=project_id)
        name=str(body.get("name") or "").strip()
        if not name or len(name)>128: raise HTTPException(status_code=400, detail="dataset name is required")
        result=get_dataset_repository().create_dataset(org_id,project_id,name,str(body.get("description") or "")[:1000],actor["user_id"])
        record("dataset.created",actor_id=actor["user_id"],resource_type="dataset",resource_id=result["dataset_id"],organization_id=org_id)
        return result

    @router.get("/organizations/{org_id}/projects/{project_id}")
    async def list_datasets(org_id: str, project_id: str, request: Request):
        require_org_permission(request, org_id, "datasets:read", project_id=project_id)
        return get_dataset_repository().list_datasets(org_id,project_id)

    @router.post("/{dataset_id}/commits")
    async def create_commit(dataset_id: str, request: Request, body: Dict[str, Any]):
        from ..repositories import get_organization_repository
        actor=getattr(request.state,"user",None)
        if not actor: raise HTTPException(status_code=401,detail="authentication required")
        repo=get_dataset_repository(); dataset=repo.dataset_scope(dataset_id) if hasattr(repo,"dataset_scope") else None
        if not dataset: raise HTTPException(status_code=404,detail="dataset not found")
        require_org_permission(request,dataset["organization_id"],"datasets:commit",project_id=dataset["project_id"])
        try: result=repo.create_commit(dataset_id,body.get("manifest"),body.get("source_uri"),body.get("message"),actor["user_id"],body.get("run_id"))
        except ValueError as exc: raise HTTPException(status_code=400,detail=str(exc)) from exc
        record("dataset.commit.created",actor_id=actor["user_id"],resource_type="dataset_commit",resource_id=result["commit_id"],organization_id=dataset["organization_id"],metadata={"dataset_id":dataset_id})
        return result

    @router.get("/{dataset_id}/commits")
    async def list_commits(dataset_id: str, request: Request, limit: int=100):
        repo=get_dataset_repository(); dataset=repo.dataset_scope(dataset_id) if hasattr(repo,"dataset_scope") else None
        if not dataset: raise HTTPException(status_code=404,detail="dataset not found")
        require_org_permission(request,dataset["organization_id"],"datasets:read",project_id=dataset["project_id"]); return repo.list_commits(dataset_id,limit)

    @router.get("/{dataset_id}/commits/{commit_id}")
    async def get_commit(dataset_id: str, commit_id: str, request: Request):
        repo=get_dataset_repository(); dataset=repo.dataset_scope(dataset_id) if hasattr(repo,"dataset_scope") else None
        if not dataset: raise HTTPException(status_code=404,detail="dataset not found")
        require_org_permission(request,dataset["organization_id"],"datasets:read",project_id=dataset["project_id"]); result=repo.get_commit(dataset_id,commit_id)
        if not result: raise HTTPException(status_code=404,detail="commit not found")
        return result

    @router.post("/{dataset_id}/refs")
    async def set_ref(dataset_id: str, request: Request, body: Dict[str, Any]):
        repo=get_dataset_repository(); dataset=repo.dataset_scope(dataset_id) if hasattr(repo,"dataset_scope") else None
        if not dataset: raise HTTPException(status_code=404,detail="dataset not found")
        actor=require_org_permission(request,dataset["organization_id"],"datasets:manage",project_id=dataset["project_id"])
        name=str(body.get("ref_name") or "").strip(); commit_id=str(body.get("commit_id") or "").strip()
        if not name or len(name)>128 or not commit_id: raise HTTPException(status_code=400,detail="ref_name and commit_id are required")
        try: result=repo.set_ref(dataset_id,name,commit_id,actor["user_id"])
        except ValueError as exc: raise HTTPException(status_code=404,detail=str(exc)) from exc
        record("dataset.ref.updated",actor_id=actor["user_id"],resource_type="dataset",resource_id=dataset_id,organization_id=dataset["organization_id"],metadata={"ref_name":name,"commit_id":commit_id}); return result

    @router.post("/{dataset_id}/rollback")
    async def rollback(dataset_id: str, request: Request, body: Dict[str, Any]):
        body=dict(body); body.setdefault("ref_name","production"); return await set_ref(dataset_id,request,body)

    @router.get("/{dataset_id}/diff")
    async def diff(dataset_id: str, request: Request, commit_a: str, commit_b: str):
        repo=get_dataset_repository(); dataset=repo.dataset_scope(dataset_id) if hasattr(repo,"dataset_scope") else None
        if not dataset: raise HTTPException(status_code=404,detail="dataset not found")
        require_org_permission(request,dataset["organization_id"],"datasets:read",project_id=dataset["project_id"])
        try: return repo.diff(dataset_id,commit_a,commit_b)
        except ValueError as exc: raise HTTPException(status_code=404,detail=str(exc)) from exc

    @router.get("/{dataset_id}/lineage")
    async def lineage(dataset_id: str, request: Request, commit_id: str):
        repo=get_dataset_repository(); dataset=repo.dataset_scope(dataset_id) if hasattr(repo,"dataset_scope") else None
        if not dataset: raise HTTPException(status_code=404,detail="dataset not found")
        require_org_permission(request,dataset["organization_id"],"datasets:read",project_id=dataset["project_id"]); return repo.lineage(dataset_id,commit_id)
    return router
