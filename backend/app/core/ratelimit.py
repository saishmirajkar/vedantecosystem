"""Fixed-window rate limiter backed by Redis, with an in-process fallback (tests / Redis outage)."""

from __future__ import annotations

import threading
import time

from app.core.config import get_settings
from app.core.errors import RateLimited

_lock = threading.Lock()
_memory: dict[str, tuple[int, float]] = {}
_redis = None
_redis_failed_at = 0.0


def _client():
    global _redis, _redis_failed_at
    if _redis is None and time.time() - _redis_failed_at > 30:
        try:
            import redis

            _redis = redis.Redis.from_url(get_settings().redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
            _redis.ping()
        except Exception:
            _redis = None
            _redis_failed_at = time.time()
    return _redis


def hit(bucket: str, identifier: str, limit: int, window_seconds: int) -> None:
    settings = get_settings()
    if not settings.rate_limit_enabled:
        return
    key = f"rl:{bucket}:{identifier}:{int(time.time() // window_seconds)}"
    count: int
    client = _client() if settings.environment != "test" else None
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_seconds + 1)
            count = int(pipe.execute()[0])
        except Exception:
            count = _memory_hit(key, window_seconds)
    else:
        count = _memory_hit(key, window_seconds)
    if count > limit:
        raise RateLimited(details={"bucket": bucket, "retry_after_seconds": window_seconds})


def _memory_hit(key: str, window: int) -> int:
    now = time.time()
    with _lock:
        if len(_memory) > 10000:
            for k, (_, exp) in list(_memory.items()):
                if exp < now:
                    _memory.pop(k, None)
        count, exp = _memory.get(key, (0, now + window))
        count += 1
        _memory[key] = (count, exp)
        return count


def reset_memory() -> None:
    with _lock:
        _memory.clear()
