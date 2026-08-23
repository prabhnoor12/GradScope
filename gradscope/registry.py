import json
import uuid
from typing import Optional, Dict

from .storage import Storage
from .repositories import get_run_repository
from .utils import collect_env_info, get_device_info, get_framework_versions


class RunRegistry:
    @staticmethod
    def start_run(framework: str, config: Optional[dict] = None, name: Optional[str] = None, tags: Optional[Dict[str, str]] = None, owner_id: Optional[str] = None, org_id: Optional[str] = None, team_id: Optional[str] = None, project_id: Optional[str] = None) -> str:
        run_id = str(uuid.uuid4())
        env = collect_env_info(framework)
        env["device"] = get_device_info(framework)
        env["framework_versions"] = get_framework_versions(framework)
        meta = dict(config or {})
        if name:
            meta["name"] = name
        if tags:
            meta["tags"] = tags
        repository = get_run_repository()
        if not repository.scope_exists(org_id, team_id, project_id):
            raise ValueError("invalid organization, team, or project scope")
        repository.insert_run(run_id, framework, json.dumps(meta), json.dumps(env), owner_id or "local", org_id, team_id, project_id)
        repository.mark_run_status(run_id, "running")
        return run_id

    @staticmethod
    def update_tags(run_id: str, tags: Dict[str, str]) -> None:
        repository = get_run_repository()
        cfg = repository.get_run_config(run_id)
        if cfg is None:
            return
        existing = cfg.get("tags", {})
        existing.update(tags)
        cfg["tags"] = existing
        repository.update_run_config(run_id, json.dumps(cfg))

    @staticmethod
    def get_run_config(run_id: str) -> Optional[dict]:
        return get_run_repository().get_run_config(run_id)
