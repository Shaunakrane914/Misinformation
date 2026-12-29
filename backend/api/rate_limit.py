"""Bounded per-IP inbound sliding-window rate limiter for Aegis Protocol API."""

from __future__ import annotations

from collections import OrderedDict, deque
import math
import threading
import time
from typing import Deque, Tuple


class BoundedIPRateLimiter:
    """Thread-safe per-IP + bucket sliding-window rate limiter with O(1) LRU IP eviction."""

    def __init__(
        self,
        max_requests: int = 120,
        window_seconds: float = 60.0,
        max_tracked_ips: int = 4096,
    ) -> None:
        if max_requests <= 0 or window_seconds <= 0 or max_tracked_ips <= 0:
            raise ValueError("Rate limiter parameters must be strictly positive")
        self.max_requests = int(max_requests)
        self.window_seconds = float(window_seconds)
        self.max_tracked_ips = int(max_tracked_ips)
        self._lock = threading.Lock()
        self._buckets: "OrderedDict[Tuple[str, str], Deque[float]]" = OrderedDict()

    def allow(
        self,
        client_ip: str,
        bucket: str = "default",
        max_requests: int | None = None,
    ) -> Tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        limit = int(max_requests) if max_requests is not None else self.max_requests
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


inbound_rate_limiter = BoundedIPRateLimiter(max_requests=120, window_seconds=60.0, max_tracked_ips=4096)
