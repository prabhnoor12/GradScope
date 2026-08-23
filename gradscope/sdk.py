"""Small, dependency-free Python event SDK for GradScope ingestion."""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import json
import logging
import queue
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger("gradscope.sdk")
_SECRET_KEYS = {"password", "passwd", "secret", "token", "api_key", "apikey", "authorization", "cookie", "set-cookie"}


def _safe(value: Any, depth: int = 0):
    if depth > 6: return "[truncated]"
    if isinstance(value, dict):
        return {str(k): "[redacted]" if str(k).lower().replace("-", "_") in _SECRET_KEYS else _safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [_safe(v, depth + 1) for v in value[:100]]
    if isinstance(value, (str, int, float, bool)) or value is None: return value if not isinstance(value, str) else value[:10000]
    return str(value)[:1000]


class Client:
    def __init__(self, dsn: str, environment: Optional[str] = None, release: Optional[str] = None, max_queue: int = 1000, flush_interval: float = 1.0):
        if not dsn or "." not in dsn:
            raise ValueError("dsn must be a project DSN")
        self.dsn = dsn
        self.endpoint = self._endpoint(dsn)
        self.environment = environment
        self.release = release
        self._queue = queue.Queue(maxsize=max(1, max_queue))
        self._stop = threading.Event()
        self._flush_interval = max(0.1, flush_interval)
        self._tags: Dict[str, Any] = {}
        self._contexts: Dict[str, Any] = {}
        self._breadcrumbs = []
        self._user: Optional[Dict[str, Any]] = None
        self._worker = threading.Thread(target=self._run, name="gradscope-sdk", daemon=True)
        self._worker.start()
        atexit.register(self.close)

    @staticmethod
    def _endpoint(dsn: str) -> str:
        if dsn.startswith("http://") or dsn.startswith("https://"):
            base, key = dsn.rsplit("/", 1)
            return base.rstrip("/") + "/api/v1/projects/" + key + "/envelope"
        raise ValueError("dsn must include an http:// or https:// server URL")

    def set_user(self, user: Optional[Dict[str, Any]]): self._user = dict(user) if user else None
    def set_tag(self, key: str, value: Any): self._tags[str(key)] = value
    def set_context(self, key: str, value: Dict[str, Any]): self._contexts[str(key)] = dict(value)
    def add_breadcrumb(self, message: str, category: Optional[str] = None, level: str = "info", data: Optional[Dict[str, Any]] = None):
        self._breadcrumbs.append({"timestamp": time.time(), "message": str(message)[:1000], "category": category, "level": level, "data": data or {}})
        del self._breadcrumbs[:-100]

    def capture_message(self, message: str, level: str = "info", **kwargs) -> str:
        return self.capture_event("message", message=message, severity=level, **kwargs)

    def capture_exception(self, exception: Optional[BaseException] = None, **kwargs) -> str:
        exception = exception or traceback.format_exc()
        if isinstance(exception, BaseException):
            trace = "".join(traceback.format_exception(type(exception), exception, exception.__traceback__))
            data = {"type": f"{type(exception).__module__}.{type(exception).__qualname__}", "value": str(exception), "traceback": trace}
        else:
            data = {"type": "Exception", "value": str(exception), "traceback": str(exception)}
        return self.capture_event("exception", exception=data, **kwargs)

    def capture_event(self, event_type: str, **fields) -> str:
        event = {"event_id": "evt_" + uuid.uuid4().hex, "timestamp": time.time(), "event_type": event_type, "environment": self.environment, "release": self.release, "tags": dict(self._tags), "contexts": json.loads(json.dumps(self._contexts, default=str)), "breadcrumbs": list(self._breadcrumbs), "user": self._user}
        event.update({k: v for k, v in fields.items() if v is not None})
        event = _safe(event)
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            logger.warning("GradScope SDK event queue is full; dropping event")
        return event["event_id"]

    @contextmanager
    def start_span(self, name: str, trace_id: Optional[str] = None, parent_span_id: Optional[str] = None, kind: str = "internal", **attributes):
        trace_id = trace_id or uuid.uuid4().hex
        span_id = uuid.uuid4().hex[:16]
        started = time.time()
        try:
            yield {"trace_id": trace_id, "span_id": span_id, "parent_span_id": parent_span_id}
        except Exception as exc:
            self.capture_exception(exc, trace_id=trace_id, span_id=span_id, contexts={"span": {"name": name, "kind": kind, "attributes": attributes}})
            raise
        finally:
            self.capture_event("transaction", trace_id=trace_id, span_id=span_id,
                contexts={"span": {"name": name, "kind": kind, "attributes": attributes, "start_time": started, "end_time": time.time()}})

    def flush(self, timeout: float = 5.0):
        deadline = time.monotonic() + max(0, timeout)
        while not self._queue.empty() and time.monotonic() < deadline:
            time.sleep(0.01)

    def close(self):
        if self._stop.is_set(): return
        self.flush(2.0); self._stop.set(); self._worker.join(timeout=2.0)

    def _run(self):
        while not self._stop.is_set() or not self._queue.empty():
            try: event = self._queue.get(timeout=self._flush_interval)
            except queue.Empty: continue
            try: self._send(event)
            except Exception: logger.debug("GradScope SDK delivery failed", exc_info=True)
            finally: self._queue.task_done()

    def _send(self, event):
        body = json.dumps(event, separators=(",", ":"), default=str).encode("utf-8")
        request = urllib.request.Request(self.endpoint, data=body, headers={"Content-Type": "application/json", "User-Agent": "gradscope-python-sdk/0.1"}, method="POST")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    if response.status < 500: return
            except urllib.error.HTTPError as exc:
                if exc.code < 500: return
            except (OSError, urllib.error.URLError): pass
            time.sleep(0.1 * (2 ** attempt))


_client: Optional[Client] = None


def init(dsn: str, **kwargs) -> Client:
    global _client
    if _client: _client.close()
    _client = Client(dsn, **kwargs)
    return _client


def get_client() -> Optional[Client]: return _client


def capture_exception(exception=None, **kwargs):
    if _client: return _client.capture_exception(exception, **kwargs)
    return None


def capture_message(message, **kwargs):
    if _client: return _client.capture_message(message, **kwargs)
    return None


def start_span(name: str, **kwargs):
    if _client:
        return _client.start_span(name, **kwargs)
    return _NullSpan()


class _NullSpan:
    def __enter__(self): return {"trace_id": None, "span_id": None, "parent_span_id": None}
    def __exit__(self, exc_type, exc, tb): return False
