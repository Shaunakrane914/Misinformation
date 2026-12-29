"""Bounded per-IP inbound sliding-window rate limiter for Aegis Protocol API."""

from __future__ import annotations

from collections import OrderedDict, deque
import logging
import math
import os
import threading
import time
from typing import Any, Deque, Optional, Tuple

logger = logging.getLogger(__name__)


class BoundedIPRateLimiter:
    """Thread-safe per-IP + bucket sliding-window rate limiter with O(1) LRU IP eviction.

    When `use_env_redis=True` and `AEGIS_REDIS_URL` is configured, delegates to
    `RedisSlidingWindowRateLimiter` for cross-replica enforcement, falling back
    to local bounded memory if Redis errors and `AEGIS_RATE_LIMIT_FAIL_OPEN` is true.
    """

    def __init__(
        self,
        max_requests: int = 120,
        window_seconds: float = 60.0,
        max_tracked_ips: int = 4096,
        *,
        use_env_redis: bool = False,
    ) -> None:
        if max_requests <= 0 or window_seconds <= 0 or max_tracked_ips <= 0:
            raise ValueError("Rate limiter parameters must be strictly positive")
        self.max_requests = int(max_requests)
        self.window_seconds = float(window_seconds)
        self.max_tracked_ips = int(max_tracked_ips)
        self._use_env_redis = bool(use_env_redis)
        self._lock = threading.Lock()
        self._buckets: "OrderedDict[Tuple[str, str], Deque[float]]" = OrderedDict()
        self._redis_url_cached: Optional[str] = None
        self._redis_fail_open_cached: Optional[bool] = None
        self._redis_limiter: Optional[Any] = None

    def _get_redis_limiter(self) -> Tuple[Optional[Any], bool]:
        if not self._use_env_redis:
            return None, True
        from backend.infrastructure.redis_backend import RedisSlidingWindowRateLimiter, get_redis_url

        redis_url = get_redis_url()
        if not redis_url:
            return None, True
        fail_open = os.getenv("AEGIS_RATE_LIMIT_FAIL_OPEN", "true").strip().lower() in {"1", "true", "yes"}
        with self._lock:
            if (
                self._redis_limiter is None
                or self._redis_url_cached != redis_url
                or self._redis_fail_open_cached != fail_open
            ):
                self._redis_limiter = RedisSlidingWindowRateLimiter(
                    redis_url=redis_url,
                    max_requests=self.max_requests,
                    window_seconds=self.window_seconds,
                    fail_open=fail_open,
                )
                self._redis_url_cached = redis_url
                self._redis_fail_open_cached = fail_open
            return self._redis_limiter, fail_open

    def allow(
        self,
        client_ip: str,
        bucket: str = "default",
        max_requests: int | None = None,
    ) -> Tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        limit = int(max_requests) if max_requests is not None else self.max_requests
        redis_limiter, fail_open = self._get_redis_limiter()
        if redis_limiter is not None:
            try:
                return redis_limiter.allow_or_raise(client_ip, bucket=bucket, max_requests=limit)
            except Exception as exc:
                logger.warning(
                    "[RateLimit] Redis backend unavailable (fail_open=%s): %s: %s",
                    fail_open,
                    type(exc).__name__,
                    exc,
                )
                if not fail_open:
                    return False, 1

        now = time.monotonic()
        cutoff = now - self.window_seconds
        key = ((client_ip or "unknown")[:64], bucket)

        with self._lock:
            hits = self._buckets.get(key)
            if hits is None:
                if len(self._buckets) >= self.max_tracked_ips:
                    self._buckets.popitem(last=False)
                hits = deque()
                self._buckets[key] = hits
            else:
                self._buckets.move_to_end(key, last=True)

            while hits and hits[0] <= cutoff:
                hits.popleft()

            if len(hits) >= limit:
                retry_after = max(1, int(math.ceil(hits[0] + self.window_seconds - now)))
                return False, retry_after

            hits.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._buckets)


inbound_rate_limiter = BoundedIPRateLimiter(
    max_requests=120,
    window_seconds=60.0,
    max_tracked_ips=4096,
    use_env_redis=True,
)
