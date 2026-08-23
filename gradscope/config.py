from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


@dataclass
class GradScopeConfig:
    db_path: Optional[str] = None
    flush_interval: int = 50
    vanish_thresh: float = 1e-8
    explode_thresh: float = 1e3
    spike_factor: float = 5.0
    metric_spike_factor: float = 3.0
    window_size: int = 20
    rate_limit_steps: int = 50
    z_thresh: float = 4.0
    cv_thresh: float = 2.0
    crash_timeout_seconds: int = 300
    api_rate_limit: int = 120
    api_rate_window_seconds: int = 60
    monitor_every_n_steps: int = 1
    capture_per_layer: bool = True
    capture_update_norm: bool = True
    alert_warmup_steps: int = 0
    alert_baseline_min_samples: int = 5
    incident_buffer_steps: int = 100
    capture_batch_metadata: bool = False
    fast_monitor_every_n_steps: int = 10
    capture_model_details: bool = True


_config: GradScopeConfig = None  # type: ignore[assignment]


def _env_float(name: str, default: float) -> float:
    val = os.environ.get(name)
    if val is None:
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    val = os.environ.get(name)
    if val is None:
        return default
    try:
        return int(val)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.lower() in {"1", "true", "yes", "on"}


def default_config() -> GradScopeConfig:
    return GradScopeConfig(
        db_path=os.environ.get("GRADSCOPE_DB"),
        flush_interval=_env_int("GRADSCOPE_FLUSH_INTERVAL", 50),
        vanish_thresh=_env_float("GRADSCOPE_VANISH_THRESH", 1e-8),
        explode_thresh=_env_float("GRADSCOPE_EXPLODE_THRESH", 1e3),
        spike_factor=_env_float("GRADSCOPE_SPIKE_FACTOR", 5.0),
        metric_spike_factor=_env_float("GRADSCOPE_METRIC_SPIKE_FACTOR", 3.0),
        window_size=_env_int("GRADSCOPE_WINDOW_SIZE", 20),
        rate_limit_steps=_env_int("GRADSCOPE_RATE_LIMIT_STEPS", 50),
        z_thresh=_env_float("GRADSCOPE_Z_THRESH", 4.0),
        cv_thresh=_env_float("GRADSCOPE_CV_THRESH", 2.0),
        crash_timeout_seconds=_env_int("GRADSCOPE_CRASH_TIMEOUT_SECONDS", 300),
        api_rate_limit=_env_int("GRADSCOPE_API_RATE_LIMIT", 120),
        api_rate_window_seconds=_env_int("GRADSCOPE_API_RATE_WINDOW_SECONDS", 60),
        monitor_every_n_steps=max(_env_int("GRADSCOPE_MONITOR_EVERY_N_STEPS", 1), 1),
        capture_per_layer=_env_bool("GRADSCOPE_CAPTURE_PER_LAYER", True),
        capture_update_norm=_env_bool("GRADSCOPE_CAPTURE_UPDATE_NORM", True),
        alert_warmup_steps=max(_env_int("GRADSCOPE_ALERT_WARMUP_STEPS", 0), 0),
        alert_baseline_min_samples=max(_env_int("GRADSCOPE_ALERT_BASELINE_MIN_SAMPLES", 5), 1),
        incident_buffer_steps=max(_env_int("GRADSCOPE_INCIDENT_BUFFER_STEPS", 100), 0),
        capture_batch_metadata=_env_bool("GRADSCOPE_CAPTURE_BATCH_METADATA", False),
        fast_monitor_every_n_steps=max(_env_int("GRADSCOPE_FAST_MONITOR_EVERY_N_STEPS", 10), 1),
        capture_model_details=_env_bool("GRADSCOPE_CAPTURE_MODEL_DETAILS", True),
    )


def get_config() -> GradScopeConfig:
    global _config
    if _config is None:
        _config = default_config()
    return _config


def set_config(cfg: GradScopeConfig) -> None:
    global _config
    _config = cfg
