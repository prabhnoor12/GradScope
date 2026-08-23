"""Low-overhead visibility into GradScope's own runtime cost.

The tracker measures the time spent handling instrumentation callbacks and can
optionally compare it with user-measured training-step wall time. It never
raises into training code and reports storage health alongside the timings.
"""

from __future__ import annotations

import statistics
import threading
import time
import math
import logging
from contextlib import contextmanager
from typing import Dict, Iterator, Optional


logger = logging.getLogger(__name__)


class PerformanceTracker:
    """Collect bounded, process-local performance measurements for one run."""

    _active = {}
    _active_lock = threading.Lock()

    def __init__(self, max_samples: int = 2000):
        self._max_samples = max(1, int(max_samples))
        self._callback_samples = []
        self._step_samples = []
        self._lock = threading.Lock()

    @classmethod
    def register(cls, run_id: str, tracker: "PerformanceTracker") -> None:
        with cls._active_lock:
            cls._active[run_id] = tracker

    @classmethod
    def unregister(cls, run_id: str) -> None:
        with cls._active_lock:
            cls._active.pop(run_id, None)

    @classmethod
    def for_run(cls, run_id: str):
        with cls._active_lock:
            return cls._active.get(run_id)

    def record_callback(self, duration_ms: float) -> None:
        duration_ms = float(duration_ms)
        if not math.isfinite(duration_ms):
            return
        with self._lock:
            self._callback_samples.append(max(duration_ms, 0.0))
            del self._callback_samples[:-self._max_samples]

    def record_step(self, duration_ms: float) -> None:
        duration_ms = float(duration_ms)
        if not math.isfinite(duration_ms):
            return
        with self._lock:
            self._step_samples.append(max(duration_ms, 0.0))
            del self._step_samples[:-self._max_samples]

    @contextmanager
    def measure_step(self) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.record_step((time.perf_counter() - started) * 1000.0)

    @staticmethod
    def _summary(samples) -> Dict[str, Optional[float]]:
        if not samples:
            return {"count": 0, "total_ms": 0.0, "avg_ms": None, "p95_ms": None}
        ordered = sorted(samples)
        index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * 0.95) - 1))
        return {
            "count": len(samples),
            "total_ms": round(sum(samples), 3),
            "avg_ms": round(statistics.fmean(samples), 3),
            "p95_ms": round(ordered[index], 3),
        }

    @classmethod
    def _storage_report(cls) -> Dict:
        from .storage import Storage

        try:
            storage = Storage.metrics()
            error = None
        except Exception as exc:
            logger.warning("GradScope performance report could not read storage metrics: %s", exc)
            storage = {}
            error = repr(exc)
        return {
            "telemetry_dropped": storage.get("dropped_events", 0),
            "writer_latency_ms": storage.get("last_write_latency_ms"),
            "writer_failures": storage.get("write_failures", 0),
            "queue_depth": storage.get("queue_depth"),
            "storage_error": error,
        }

    @classmethod
    def storage_only_report(cls) -> Dict:
        report = {
            "instrumentation_overhead_percent": None,
            "instrumentation_callback": {"count": 0, "total_ms": 0.0, "avg_ms": None, "p95_ms": None},
            "training_step": {"count": 0, "total_ms": 0.0, "avg_ms": None, "p95_ms": None},
            "measurement": "run is no longer attached; storage metrics only",
        }
        report.update(cls._storage_report())
        report["status"] = "degraded" if report["storage_error"] or report["writer_failures"] else "ok"
        return report

    def snapshot(self) -> Dict:

        with self._lock:
            callbacks = list(self._callback_samples)
            steps = list(self._step_samples)
        callback_summary = self._summary(callbacks)
        step_summary = self._summary(steps)
        overhead_percent = None
        if step_summary["total_ms"] and step_summary["total_ms"] > 0:
            overhead_percent = round(callback_summary["total_ms"] / step_summary["total_ms"] * 100.0, 3)
        report = {
            "instrumentation_overhead_percent": overhead_percent,
            "instrumentation_callback": callback_summary,
            "training_step": step_summary,
            "measurement": "callback time divided by measured training-step time" if steps else "call run.measure_step() around training steps to calculate overhead percentage",
        }
        report.update(self._storage_report())
        report["status"] = "degraded" if report["storage_error"] or report["writer_failures"] else "ok"
        return report
