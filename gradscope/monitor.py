import os
import time
import logging
import traceback
import copy
import math
import random
import time
from collections import deque
from contextlib import contextmanager
from typing import Any, Optional, Callable, Dict

from .registry import RunRegistry
from .backends.torch import TorchMonitor
from .backends.tf import TFMonitor


logger = logging.getLogger(__name__)


class GradScopeRun:
    def __init__(self, run_id: str, backend: Any, name: Optional[str] = None, tags: Optional[Dict[str, str]] = None, config: Optional[dict] = None):
        from .storage import Storage
        from .alerts import AlertRules
        from .utils import EMA as _EMA
        from .config import get_config

        self.run_id = run_id
        self.backend = backend
        self.name = name
        self.tags = tags or {}
        self.config = config or {}
        cfg = get_config()
        self._incident_buffer_size = max(int(self.config.get("incident_buffer_steps", cfg.incident_buffer_steps)), 0)
        self._capture_batch_metadata = bool(self.config.get("capture_batch_metadata", cfg.capture_batch_metadata))
        self._flight_recorder = deque(maxlen=self._incident_buffer_size)
        self._current_flight_step = None
        self._latest_metrics: Dict[str, Dict[str, Any]] = {}
        self._context: Dict[str, Any] = {}
        self._last_successful_step: Optional[int] = None
        self._handlers: list[Callable[[Dict], None]] = []
        self._metric_ema: Dict[str, Any] = {}
        self._ema_cls = _EMA
        self._rules = AlertRules()
        self._closed = False
        self._failed = False
        self._failure_context: Optional[Dict[str, Any]] = None
        from .performance import PerformanceTracker
        self._performance = PerformanceTracker()
        PerformanceTracker.register(self.run_id, self._performance)
        backend._event_callback = self._on_backend_event
        Storage.register_listener(self._on_event)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc is not None:
                self.mark_failure(repr(exc), traceback_text="".join(traceback.format_exception(exc_type, exc, tb)), exception_type=f"{type(exc).__module__}.{type(exc).__qualname__}")
        except Exception:
            # Diagnostics must not replace the exception raised by training.
            logger.exception("GradScope could not persist failure context for run %s", self.run_id)
        finally:
            try:
                self.close()
            except Exception:
                logger.exception("GradScope could not close run %s cleanly", self.run_id)
        return False

    def mark_epoch(self, epoch: int):
        self.backend.set_epoch(epoch)

    def log_metric(self, name: str, value: float, step: Optional[int] = None, epoch: Optional[int] = None):
        from .storage import Storage
        s = step if step is not None else getattr(self.backend, "step", 0)
        e = epoch if epoch is not None else getattr(self.backend, "epoch", None)
        ema_obj = self._metric_ema.get(name) or self._ema_cls(0.95)
        self._metric_ema[name] = ema_obj
        ema_val = ema_obj.update(value)
        self._latest_metrics[name] = {"value": self._json_safe(value), "step": s, "epoch": e}
        self._record_flight_metric(name, value, s, e)
        Storage.record_event(self.run_id, "metric_logged", step=s, epoch=e, payload={"name": name, "value": self._json_safe(value), "context": copy.deepcopy(self._context)})
        Storage.insert_metric(self.run_id, s, e, name, value)
        self._rules.evaluate_metric(self.run_id, s, e, name, value, ema_val)

    def log_system_metrics(self, prefix: str = "sys"):
        from .utils import system_usage

        try:
            stats = system_usage(getattr(self.backend, "framework", None))
        except TypeError:
            # Preserve compatibility with lightweight test/app overrides that
            # expose the older zero-argument utility signature.
            stats = system_usage()
        s = getattr(self.backend, "step", 0)
        e = getattr(self.backend, "epoch", None)
        for key, value in stats.items():
            if isinstance(value, (int, float)):
                self.log_metric(f"{prefix}.{key}", float(value), step=s, epoch=e)
            elif isinstance(value, (list, tuple)):
                for idx, v in enumerate(value):
                    try:
                        fv = float(v)
                    except Exception:
                        continue
                    self.log_metric(f"{prefix}.{key}.{idx}", fv, step=s, epoch=e)

    def add_alert_handler(self, fn: Callable[[Dict], None]):
        self._handlers.append(fn)

    def set_tag(self, key: str, value: str):
        self.tags[key] = value

    def set_context(self, **context: Any) -> None:
        """Set metadata associated with subsequent steps without storing raw data."""
        self._context.update({key: self._json_safe(value) for key, value in context.items()})
        from .storage import Storage
        Storage.record_event(self.run_id, "training_context", step=getattr(self.backend, "step", 0), epoch=getattr(self.backend, "epoch", None), payload={"context": copy.deepcopy(self._context), "capture_batch_metadata": self._capture_batch_metadata})

    def clear_context(self) -> None:
        from .storage import Storage
        self._context.clear()
        Storage.record_event(self.run_id, "training_context_cleared", step=getattr(self.backend, "step", 0), epoch=getattr(self.backend, "epoch", None))

    @contextmanager
    def measure_step(self):
        """Measure one user training step for an overhead percentage report."""
        with self._performance.measure_step():
            yield

    def performance(self) -> Dict[str, Any]:
        """Return instrumentation cost and storage delivery health."""
        return self._performance.snapshot()

    def no_critical_alerts(self, include_high: bool = False) -> bool:
        """Return whether this run has no critical (or optionally high) alerts."""
        from .ci import critical_alerts
        return not critical_alerts(self.run_id, include_high=include_high)

    def assert_healthy(self, include_high: bool = False) -> None:
        """Raise an assertion with actionable CI-friendly alert details."""
        from .ci import critical_alerts, render_ci_annotations
        alerts = critical_alerts(self.run_id, include_high=include_high)
        if alerts:
            raise AssertionError(render_ci_annotations(alerts, "github"))

    def record_checkpoint(self, checkpoint_id: Optional[str] = None, **metadata: Any) -> None:
        from .storage import Storage
        Storage.record_event(self.run_id, "checkpoint_saved", step=getattr(self.backend, "step", 0), epoch=getattr(self.backend, "epoch", None), payload={"checkpoint_id": checkpoint_id, **{k: self._json_safe(v) for k, v in metadata.items()}})

    def mark_failure(self, reason: str, traceback_text: Optional[str] = None, exception_type: Optional[str] = None):
        from .storage import Storage

        step = getattr(self.backend, "step", 0)
        epoch = getattr(self.backend, "epoch", None)
        if self._closed:
            return
        self._failed = True
        self._failure_context = self._build_failure_context(reason, traceback_text, exception_type, step, epoch)
        Storage.insert_alert(self.run_id, step, epoch, "run_failure", reason, "critical", evidence=self._failure_context)
        Storage.record_event(self.run_id, "exception", step=step, epoch=epoch, severity="critical", message=reason, payload=self._failure_context)
        try:
            from .sdk import get_client
            client = get_client()
            if client:
                client.capture_event("exception", severity="critical", message=reason,
                    exception={"type": exception_type or "Exception", "value": reason, "traceback": traceback_text or ""},
                    contexts={"run": {"run_id": self.run_id}, **copy.deepcopy(self._context)})
        except Exception:
            logger.debug("GradScope SDK failure event could not be queued", exc_info=True)
        self._persist_incident("exception", "critical")
        Storage.mark_run_status(self.run_id, "failed", failure_context=self._failure_context)
        rules = getattr(self.backend, "rules", None)
        stats = getattr(self.backend, "last_grad_stats", None)
        if rules is not None and stats is not None:
            try:
                rules.attribute_failure(self.run_id, step, epoch, stats)
            except Exception:
                self.internal_warning("failure_attribution_failed", exception=traceback.format_exc())

    def close(self):
        if self._closed:
            return
        self._closed = True
        from .storage import Storage
        try:
            self.backend.close()
            final_status = "failed" if self._failed else "completed"
            Storage.record_event(self.run_id, "performance_summary", step=getattr(self.backend, "step", 0), epoch=getattr(self.backend, "epoch", None), payload=self.performance())
            Storage.record_event(self.run_id, "run_closed", step=getattr(self.backend, "step", 0), epoch=getattr(self.backend, "epoch", None), severity="error" if self._failed else "info", payload={"status": final_status})
            Storage.mark_run_status(self.run_id, final_status, failure_context=self._failure_context if self._failed else None)
        finally:
            Storage.unregister_listener(self._on_event)
            from .performance import PerformanceTracker
            PerformanceTracker.unregister(self.run_id)

    def summary(self) -> Dict:
        from .report import run_summary
        return run_summary(self.run_id)

    def _on_event(self, event: str, payload: Dict):
        if event == "alert":
            if payload.get("run_id") != self.run_id:
                return
            try:
                from .storage import Storage
                from .issues import failure_fingerprint
                Storage.record_event(self.run_id, "alert_raised", step=payload.get("step"), epoch=payload.get("epoch"), severity=payload.get("severity", "warning"), message=payload.get("message"), payload={"type": payload.get("type"), "evidence": payload.get("evidence", {})})
                run = Storage.get_run_metadata(self.run_id) or {"run_id": self.run_id}
                issue = failure_fingerprint(self.run_id, payload, run)
                Storage.upsert_issue(self.run_id, issue["fingerprint"], issue["title"], issue["dimensions"], payload.get("step"))
                self._persist_incident("alert", payload.get("severity", "warning"))
            except Exception:
                self.internal_warning("alert_snapshot_failed", exception=traceback.format_exc())
            for fn in list(self._handlers):
                try:
                    fn(payload)
                except Exception:
                    self.internal_warning("alert_handler_failed", exception=traceback.format_exc())

    def _on_backend_event(self, event: str, payload: Dict[str, Any]) -> None:
        started = time.perf_counter()
        try:
            from .storage import Storage
            step = payload.get("step", getattr(self.backend, "step", 0))
            epoch = payload.get("epoch", getattr(self.backend, "epoch", None))
            self._record_flight_step(step, epoch, payload)
            if event == "optimizer_step":
                self._last_successful_step = step
            Storage.record_event(self.run_id, event, step=step, epoch=epoch, payload={"sampled": payload.get("sampled", False), "gradient_count": len(payload.get("grad_stats", [])), "update_count": len(payload.get("update_stats", [])), "context": copy.deepcopy(self._context)})
        except Exception:
            logger.exception("GradScope backend event handling failed for run %s", self.run_id)
        finally:
            self._performance.record_callback((time.perf_counter() - started) * 1000.0)

    def _record_flight_step(self, step: int, epoch: Optional[int], payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self._incident_buffer_size == 0:
            return {"step": step, "epoch": epoch, "metrics": {}, "context": copy.deepcopy(self._context)}
        if self._current_flight_step != step:
            self._flight_recorder.append({"step": step, "epoch": epoch, "metrics": {}, "context": copy.deepcopy(self._context)})
            self._current_flight_step = step
        record = self._flight_recorder[-1]
        if payload:
            if payload.get("grad_stats"):
                record["gradient_stats"] = copy.deepcopy(payload["grad_stats"])
            if payload.get("update_stats"):
                record["update_stats"] = copy.deepcopy(payload["update_stats"])
        return record

    def _record_flight_metric(self, name: str, value: Any, step: int, epoch: Optional[int]) -> None:
        record = self._record_flight_step(step, epoch)
        record["metrics"][name] = self._json_safe(value)

    def _persist_incident(self, trigger: str, severity: str) -> None:
        from .storage import Storage
        if not self._flight_recorder:
            return
        Storage.record_event(self.run_id, "incident_snapshot", step=getattr(self.backend, "step", 0), epoch=getattr(self.backend, "epoch", None), severity=severity, payload={"trigger": trigger, "steps": copy.deepcopy(list(self._flight_recorder)), "context": copy.deepcopy(self._context)})

    def _build_failure_context(self, reason: str, traceback_text: Optional[str], exception_type: Optional[str], step: int, epoch: Optional[int]) -> Dict[str, Any]:
        from .utils import collect_env_info, get_device_info, system_usage
        return {
            "exception": {"type": exception_type or "Exception", "message": reason, "traceback": traceback_text or ""},
            "step": step,
            "epoch": epoch,
            "last_successful_step": self._last_successful_step,
            "metrics": copy.deepcopy(self._latest_metrics),
            "recent_steps": copy.deepcopy(list(self._flight_recorder)),
            "context": copy.deepcopy(self._context),
            "optimizer": self._optimizer_info(),
            "model": self._model_info(),
            "runtime": {"environment": collect_env_info(getattr(self.backend, "framework", self.config.get("framework", "unknown"))), "device": get_device_info(getattr(self.backend, "framework", None)), "system": system_usage(getattr(self.backend, "framework", None)), "random": self._random_state_info()},
        }

    def _model_info(self) -> Dict[str, Any]:
        model = getattr(self.backend, "model", None)
        info = {"type": f"{type(model).__module__}.{type(model).__qualname__}" if model is not None else None}
        if self.config.get("capture_model_details", True) is False:
            return info
        try:
            if hasattr(model, "parameters"):
                params = list(model.parameters())
                info.update({"training": bool(getattr(model, "training", False)), "parameter_count": sum(p.numel() for p in params), "trainable_parameter_count": sum(p.numel() for p in params if getattr(p, "requires_grad", False))})
            elif hasattr(model, "trainable_variables"):
                variables = list(model.trainable_variables)
                info.update({"training": getattr(model, "training", None), "parameter_count": sum(int(v.shape.num_elements()) for v in variables), "trainable_parameter_count": sum(int(v.shape.num_elements()) for v in variables)})
        except Exception as exc:
            self.internal_warning("model_context_failed", exception=repr(exc))
        return info

    def _optimizer_info(self) -> Dict[str, Any]:
        optimizer = getattr(self.backend, "optimizer", None)
        info = {"type": f"{type(optimizer).__module__}.{type(optimizer).__qualname__}" if optimizer is not None else None, "learning_rates": []}
        try:
            for group in getattr(optimizer, "param_groups", []):
                info["learning_rates"].append(self._json_safe(group.get("lr")))
            if not info["learning_rates"] and hasattr(optimizer, "learning_rate"):
                info["learning_rates"].append(self._json_safe(optimizer.learning_rate))
            info["defaults"] = {key: self._json_safe(value) for key, value in getattr(optimizer, "defaults", {}).items() if key != "params"}
        except Exception as exc:
            self.internal_warning("optimizer_context_failed", exception=repr(exc))
        return info

    @staticmethod
    def _random_state_info() -> Dict[str, Any]:
        result = {"python_state_head": random.getstate()[1][0]}
        try:
            import numpy as np
            result["numpy_state_head"] = int(np.random.get_state()[1][0])
        except Exception:
            pass
        try:
            import torch
            result["torch_initial_seed"] = int(torch.initial_seed())
        except Exception:
            pass
        return result

    @staticmethod
    def _json_safe(value: Any) -> Any:
        try:
            if value is None or isinstance(value, (str, bool, int)):
                return value
            if isinstance(value, float):
                return value if math.isfinite(value) else str(value)
            if isinstance(value, dict):
                return {str(k): GradScopeRun._json_safe(v) for k, v in list(value.items())[:100]}
            if isinstance(value, (list, tuple)):
                return [GradScopeRun._json_safe(v) for v in value[:100]]
            if hasattr(value, "shape") or hasattr(value, "dtype"):
                return {"type": f"{type(value).__module__}.{type(value).__qualname__}", "shape": str(getattr(value, "shape", "")), "dtype": str(getattr(value, "dtype", "")), "device": str(getattr(value, "device", ""))}
            try:
                representation = repr(value)[:200]
            except Exception:
                representation = "<unavailable>"
            return {"type": f"{type(value).__module__}.{type(value).__qualname__}", "repr": representation}
        except Exception:
            return {"type": f"{type(value).__module__}.{type(value).__qualname__}", "repr": "<unavailable>"}

    def internal_warning(self, warning_type: str, message: Optional[str] = None, **details: Any) -> None:
        """Record diagnostics without allowing observability to affect training."""
        from .storage import Storage

        text = message or warning_type
        logger.warning("GradScope internal warning [%s] run=%s: %s", warning_type, self.run_id, text)
        try:
            Storage.record_event(
                self.run_id,
                warning_type,
                step=getattr(self.backend, "step", 0),
                epoch=getattr(self.backend, "epoch", None),
                severity="warning",
                message=text,
                payload=details,
            )
        except Exception:
            logger.exception("Unable to persist GradScope internal warning [%s]", warning_type)


def attach(model: Any, optimizer: Any, framework: Optional[str] = None, config: Optional[dict] = None, name: Optional[str] = None, tags: Optional[Dict[str, str]] = None, owner_id: Optional[str] = None, api_key: Optional[str] = None, org_id: Optional[str] = None, team_id: Optional[str] = None, project_id: Optional[str] = None) -> GradScopeRun:
    from .config import get_config
    effective_config = dict(config or {})
    if effective_config.get("profile") == "fast":
        cfg = get_config()
        effective_config.setdefault("monitor_every_n_steps", cfg.fast_monitor_every_n_steps)
        effective_config.setdefault("capture_per_layer", False)
        effective_config.setdefault("capture_update_norm", False)
        effective_config.setdefault("capture_model_details", False)
    if framework is None:
        framework = _infer_framework(model, optimizer)
    start_args = {"framework": framework, "config": effective_config, "name": name, "tags": tags}
    for key, value in (("org_id", org_id), ("team_id", team_id), ("project_id", project_id)):
        if value is not None:
            start_args[key] = value
    from .auth import authenticate, is_legacy_admin_key
    configured_auth = os.environ.get("GRADSCOPE_REQUIRE_AUTH", "").lower() in {"1", "true", "yes"} or bool(os.environ.get("GRADSCOPE_ADMIN_API_KEY")) or bool(os.environ.get("GRADSCOPE_API_KEY"))
    supplied_key = api_key or os.environ.get("GRADSCOPE_API_KEY")
    user = authenticate(supplied_key) if supplied_key else None
    if is_legacy_admin_key(supplied_key):
        user = {"user_id": "admin", "username": "admin", "role": "admin"}
    if api_key is not None and user is None:
        raise PermissionError("invalid api_key")
    if configured_auth:
        if user is None:
            raise PermissionError("a valid per-user api_key is required when authentication is enabled")
        start_args["owner_id"] = user["user_id"]
    elif user is not None:
        start_args["owner_id"] = user["user_id"]
    elif owner_id is not None:
        start_args["owner_id"] = owner_id
    if any(scope is not None for scope in (org_id, team_id, project_id)):
        if user is None:
            raise PermissionError("an authenticated user is required for scoped runs")
        from .storage import Storage
        if user.get("role") != "admin" and not Storage.user_can_access_scope(user["user_id"], org_id, team_id, project_id):
            raise PermissionError("user is not a member of the requested organization scope")
    run_id = RunRegistry.start_run(**start_args)
    try:
        if framework == "torch":
            try:
                backend = TorchMonitor(run_id, model, optimizer, config=effective_config)
            except TypeError as exc:
                if "config" not in str(exc):
                    raise
                backend = TorchMonitor(run_id, model, optimizer)
        elif framework == "tf":
            try:
                backend = TFMonitor(run_id, model, optimizer, config=effective_config)
            except TypeError as exc:
                if "config" not in str(exc):
                    raise
                backend = TFMonitor(run_id, model, optimizer)
        else:
            raise ValueError("Unsupported framework")
    except Exception as exc:
        from .storage import Storage
        reason = f"monitor initialization failed: {exc!r}"
        Storage.mark_run_status(
            run_id,
            "failed",
            reason=reason,
            failure_context={
                "exception": {
                    "type": f"{type(exc).__module__}.{type(exc).__qualname__}",
                    "message": reason,
                    "traceback": traceback.format_exc(),
                },
                "step": 0,
                "epoch": None,
                "runtime": {"framework": framework},
            },
        )
        raise
    backend.framework = framework
    return GradScopeRun(run_id, backend, name=name, tags=tags, config=effective_config)


def _infer_framework(model: Any, optimizer: Any) -> str:
    try:
        import torch
        if isinstance(optimizer, torch.optim.Optimizer):
            return "torch"
    except Exception:
        pass
    try:
        import tensorflow as tf
        if isinstance(optimizer, tf.keras.optimizers.Optimizer):
            return "tf"
    except Exception:
        pass
    raise ValueError("Unable to infer framework")
