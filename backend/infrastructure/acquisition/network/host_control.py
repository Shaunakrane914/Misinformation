"""Thread-safe per-host request spacing and failure cooldown circuit-breaker.

Prevents burst HTTP 429 storms on shared public aggregators (e.g. news.google.com)
and avoids repeatedly stalling on hosts failing TLS handshakes (e.g. api.gdeltproject.org).
"""

from __future__ import annotations

import threading
import time
from typing import Dict, Optional

DEFAULT_HOST_MIN_INTERVALS: Dict[str, float] = {
    "sec.gov": 0.12,
    "news.google.com": 0.40,
}

_locks_mu = threading.Lock()
_host_locks: Dict[str, threading.Lock] = {}
_last_admitted: Dict[str, float] = {}
_cooldown_until: Dict[str, float] = {}
_consecutive_timeouts: Dict[str, int] = {}


def _norm_host(host: str) -> str:
    return (host or "").strip().lower().rstrip(".")


def _lock_for(host: str) -> threading.Lock:
    key = _norm_host(host)
    with _locks_mu:
        lock = _host_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _host_locks[key] = lock
        return lock


def host_cooldown_remaining(host: str) -> float:
    key = _norm_host(host)
    if not key:
        return 0.0
    until = _cooldown_until.get(key, 0.0)
    rem = until - time.monotonic()
    return max(0.0, rem)


def wait_for_host_slot(host: str, min_interval: Optional[float] = None, max_wait: float = 5.0) -> None:
    key = _norm_host(host)
    if not key:
        return
    interval = DEFAULT_HOST_MIN_INTERVALS.get(key, 0.0) if min_interval is None else float(min_interval)
    if interval <= 0.0:
        return
    lock = _lock_for(key)
    if not lock.acquire(timeout=max(0.1, max_wait)):
        raise TimeoutError(f"Host spacing deadline exhausted for {key}")
    try:
        delay = max(0.0, _last_admitted.get(key, 0.0) + interval - time.monotonic())
        if delay >= max_wait:
            raise TimeoutError(f"Host spacing exceeds remaining deadline for {key}")
        if delay:
            time.sleep(delay)
        _last_admitted[key] = time.monotonic()
    finally:
        lock.release()


def record_host_success(host: str) -> None:
    key = _norm_host(host)
    if not key:
        return
    _consecutive_timeouts.pop(key, None)
    _cooldown_until.pop(key, None)


def record_host_failure(
    host: str,
    *,
    status_code: Optional[int] = None,
    retry_after: Optional[float] = None,
    is_timeout: bool = False,
    is_tls_timeout: bool = False,
) -> None:
    key = _norm_host(host)
    if not key:
        return
    now = time.monotonic()
    if status_code == 429:
        cool = 25.0 if retry_after is None else max(5.0, min(60.0, float(retry_after)))
        _cooldown_until[key] = max(_cooldown_until.get(key, 0.0), now + cool)
        return
    if is_tls_timeout:
        _cooldown_until[key] = max(_cooldown_until.get(key, 0.0), now + 300.0)
        return
    if is_timeout:
        count = _consecutive_timeouts.get(key, 0) + 1
        _consecutive_timeouts[key] = count
        if count >= 2:
            _cooldown_until[key] = max(_cooldown_until.get(key, 0.0), now + 180.0)


def reset_host_control() -> None:
    with _locks_mu:
        _last_admitted.clear()
        _cooldown_until.clear()
        _consecutive_timeouts.clear()


reset_host_controls = reset_host_control
