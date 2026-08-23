"""Portable, non-executing reproduction bundles for failed experiments."""

import shlex
from typing import Any, Dict, Optional

from .export import export_run
from .report import investigate_run


_SENSITIVE_NAMES = ("api_key", "token", "password", "secret", "credential", "private_key")


def _redact(value: Any, key: str = "") -> Any:
    if any(name in key.lower() for name in _SENSITIVE_NAMES):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(item, key) for item in value]
    return value


def create_reproduction_bundle(run_id: str, command: Optional[str] = None) -> Dict:
    """Return evidence and instructions; never execute user code automatically."""
    data = export_run(run_id)
    investigation = investigate_run(run_id)
    run = data["run"]
    env = run.get("env", {})
    configured_command = command or run.get("config", {}).get("reproduction_command")
    launcher_command = configured_command or "<set reproduction_command or pass --command>"
    bundle = {
        "format": "gradscope-reproduction-v1",
        "run_id": run_id,
        "run": run,
        "investigation": investigation,
        "artifacts": data,
        "reproduction": {
            "git": env.get("git"),
            "git_branch": env.get("git_branch"),
            "git_dirty": env.get("git_dirty"),
            "git_diff": env.get("git_diff", ""),
            "framework": run.get("framework"),
            "command": launcher_command,
            "automatic_execution": False,
        },
    }
    # Reproduction files are routinely attached to issues and CI artifacts.
    # Do not propagate credentials accidentally stored in run config/context.
    bundle = _redact(bundle)
    safe_run_id = shlex.quote(run_id)
    bundle["launchers"] = {
        "posix": "#!/usr/bin/env sh\nset -eu\n# Review this command before execution. GradScope never runs it automatically.\n" + launcher_command + "\n",
        "powershell": "$ErrorActionPreference = 'Stop'\n# Review this command before execution. GradScope never runs it automatically.\n" + launcher_command + "\n",
        "bundle_run_id": safe_run_id,
    }
    bundle["reproduction"]["command_present"] = bool(configured_command)
    return bundle
