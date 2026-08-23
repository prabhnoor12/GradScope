"""Process-safe rate limiting with an optional Redis backend.

Redis is recommended for multi-worker/hosted deployments. The in-memory
backend is deliberately bounded and remains useful for local Docker usage.
"""
import os
import threading
import time
from collections import OrderedDict
from typing import Optional, Tuple


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class RateLimitBackendUnavailable(Exception):
    pass


class RateLimiter:
    def __init__(self, redis_url: Optional[str] = None, max_keys: int = 10000, backend: Optional[str] = None):
        self._lock = threading.Lock()
        self._windows = OrderedDict()
        self._max_keys = max_keys
        self._redis = None
        self.backend = backend or ("redis" if redis_url else "memory")
        self.error = None
        if redis_url:
            try:
                import redis
                self._redis = redis.Redis.from_url(redis_url, decode_responses=True)
                self._redis.ping()
            except Exception:
                # Fail closed is appropriate for auth abuse, but taking down a
                # local development server because Redis is absent is not.
                self._redis = None
                self.error = "redis backend unavailable"
        if self.backend == "redis" and self._redis is None:
            self.error = self.error or "GRADSCOPE_REDIS_URL is required for redis rate limiting"

    @classmethod
    def from_environment(cls):
        return cls(os.environ.get("GRADSCOPE_REDIS_URL"), backend=os.environ.get("GRADSCOPE_RATE_LIMIT_BACKEND"))

    @property
    def ready(self) -> bool:
        return self.backend != "redis" or self._redis is not None

    def check(self, key: str, limit: int, window_seconds: int) -> Tuple[int, int]:
        if self.backend == "redis" and self._redis is None:
            raise RateLimitBackendUnavailable(self.error or "redis unavailable")
        now = int(time.time())
        bucket = now // max(1, window_seconds)
        redis_key = f"gradscope:ratelimit:{key}:{bucket}"
        if self._redis is not None:
            count = int(self._redis.incr(redis_key))
            if count == 1:
                self._redis.expire(redis_key, window_seconds + 1)
        else:
            with self._lock:
                self._windows.pop(redis_key, None)
                count, _ = self._windows.get(redis_key, (0, bucket))
                count += 1
                self._windows[redis_key] = (count, bucket)
                self._windows.move_to_end(redis_key)
                while len(self._windows) > self._max_keys:
                    self._windows.popitem(last=False)
        remaining = max(0, limit - count)
        retry_after = max(1, window_seconds - (now % window_seconds))
        if count > limit:
            raise RateLimitExceeded(retry_after)
        return remaining, retry_after
