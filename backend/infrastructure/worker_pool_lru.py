"""
Systems Infrastructure: Thread-Safe O(1) TTL-LRU Cache, Bounded Worker Pool,
and Prometheus OpenMetrics Collector for Aegis Protocol.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import threading
import time
from typing import Any, Awaitable, Callable, Dict, Generic, List, Optional, Tuple, TypeVar

K = TypeVar("K")
V = TypeVar("V")


class ThreadSafeTTLLRUCache(Generic[K, V]):
    """
    Thread-safe bounded LRU cache with per-entry TTL expiration in O(1) amortized time.
    Backed by collections.OrderedDict guarded with a re-entrant mutex (RLock).
    """

    def __init__(self, maxsize: int = 256, ttl_seconds: float = 300.0) -> None:
        if maxsize <= 0:
            raise ValueError("maxsize must be positive")
        self.maxsize = maxsize
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self._store: "OrderedDict[K, Tuple[V, float]]" = OrderedDict()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, key: K) -> Optional[V]:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            val, expires_at = entry
            if now >= expires_at:
                del self._store[key]
                self.misses += 1
                return None
            self._store.move_to_end(key, last=True)
            self.hits += 1
            return val

    def put(self, key: K, value: V) -> None:
        expires_at = time.monotonic() + self.ttl_seconds
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key, last=True)
                self._store[key] = (value, expires_at)
                return
            if len(self._store) >= self.maxsize:
                self._store.popitem(last=False)
                self.evictions += 1
            self._store[key] = (value, expires_at)

    def invalidate(self, key: K) -> bool:
        with self._lock:
            return self._store.pop(key, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)


class BoundedAsyncWorkerPool:
    """
    Deterministic bounded-concurrency async task runner using asyncio.Semaphore
    and per-task timeout isolation to prevent unbounded event-loop exhaustion.
    """

    def __init__(self, max_concurrency: int = 4, task_timeout_s: float = 15.0) -> None:
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive")
        self.max_concurrency = max_concurrency
        self.task_timeout_s = task_timeout_s
        self.peak_active = 0
        self._active = 0
        self._lock = asyncio.Lock()

    async def map(self, coroutines_factories: List[Callable[[], Awaitable[Any]]]) -> List[Any]:
        sem = asyncio.Semaphore(self.max_concurrency)

        async def _run_one(factory: Callable[[], Awaitable[Any]]) -> Any:
            async with sem:
                async with self._lock:
                    self._active += 1
                    if self._active > self.peak_active:
                        self.peak_active = self._active
                try:
                    return await asyncio.wait_for(factory(), timeout=self.task_timeout_s)
                finally:
                    async with self._lock:
                        self._active -= 1

        return await asyncio.gather(*(_run_one(f) for f in coroutines_factories))


def _escape_label_value(value: Any) -> str:
    """Escape label values according to the Prometheus/OpenMetrics text format spec."""
    text = str(value)
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")


_HTTP_DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
_RETRIEVAL_DURATION_BUCKETS = (0.005, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)


class PrometheusMetricsCollector:
    """Thread-safe in-process OpenMetrics / Prometheus exposition collector with histograms."""

    def __init__(
        self,
        cache: Optional[ThreadSafeTTLLRUCache[Any, Any]] = None,
        max_series: int = 512,
    ) -> None:
        self._lock = threading.Lock()
        self.max_series = max(1, int(max_series))
        self.request_counts: Dict[Tuple[str, str, int], int] = {}
        self.latency_ms_sum: float = 0.0
        self.latency_ms_count: int = 0
        self.cache = cache

        # Real Prometheus histogram storage
        self._http_bucket_counts: Dict[float, int] = {b: 0 for b in _HTTP_DURATION_BUCKETS}
        self._http_duration_sum_s: float = 0.0
        self._http_duration_count: int = 0

        self._retrieval_bucket_counts: Dict[str, Dict[float, int]] = {}
        self._retrieval_sum_s: Dict[str, float] = {}
        self._retrieval_count: Dict[str, int] = {}

        # LLM token counter: (provider, direction) -> tokens
        self._llm_tokens: Dict[Tuple[str, str], int] = {}
        # Cache hits/misses counter: (cache_name, outcome) -> count
        self._cache_events: Dict[Tuple[str, str], int] = {}
        # Embedding drift PSI gauge
        self._embedding_drift_psi: float = 0.0

    def observe_http(self, method: str, path: str, status_code: int, duration_ms: float) -> None:
        clean_method = str(method or "UNKNOWN").upper()[:16]
        clean_path = str(path or "__unmatched__")[:200]
        clean_status = int(status_code)
        dur_ms = max(0.0, float(duration_ms))
        dur_s = dur_ms / 1000.0
        with self._lock:
            key = (clean_method, clean_path, clean_status)
            if key not in self.request_counts and len(self.request_counts) >= self.max_series:
                key = (clean_method, "__other__", clean_status)
            self.request_counts[key] = self.request_counts.get(key, 0) + 1
            self.latency_ms_sum += dur_ms
            self.latency_ms_count += 1
            for bound in _HTTP_DURATION_BUCKETS:
                if dur_s <= bound:
                    self._http_bucket_counts[bound] += 1
            self._http_duration_sum_s += dur_s
            self._http_duration_count += 1

    def observe_retrieval(self, mode: str, duration_seconds: float) -> None:
        clean_mode = str(mode or "unknown").lower()[:32]
        dur_s = max(0.0, float(duration_seconds))
        with self._lock:
            buckets = self._retrieval_bucket_counts.setdefault(
                clean_mode, {b: 0 for b in _RETRIEVAL_DURATION_BUCKETS}
            )
            for bound in _RETRIEVAL_DURATION_BUCKETS:
                if dur_s <= bound:
                    buckets[bound] += 1
            self._retrieval_sum_s[clean_mode] = self._retrieval_sum_s.get(clean_mode, 0.0) + dur_s
            self._retrieval_count[clean_mode] = self._retrieval_count.get(clean_mode, 0) + 1

    def observe_llm_tokens(self, provider: str, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
        clean_provider = str(provider or "unknown").lower()[:32]
        p_tok = max(0, int(prompt_tokens))
        c_tok = max(0, int(completion_tokens))
        with self._lock:
            if p_tok:
                k = (clean_provider, "prompt")
                self._llm_tokens[k] = self._llm_tokens.get(k, 0) + p_tok
            if c_tok:
                k = (clean_provider, "completion")
                self._llm_tokens[k] = self._llm_tokens.get(k, 0) + c_tok

    def observe_cache(self, cache_name: str, *, hit: bool) -> None:
        clean_cache = str(cache_name or "default").lower()[:32]
        outcome = "hit" if hit else "miss"
        with self._lock:
            k = (clean_cache, outcome)
            self._cache_events[k] = self._cache_events.get(k, 0) + 1

    def set_embedding_drift_psi(self, psi: float) -> None:
        with self._lock:
            self._embedding_drift_psi = max(0.0, float(psi))

    def render_openmetrics(self) -> str:
        lines = [
            "# HELP aegis_http_requests_total Total HTTP requests processed by Aegis API.",
            "# TYPE aegis_http_requests_total counter",
        ]
        with self._lock:
            for (method, path, status), cnt in sorted(self.request_counts.items()):
                lines.append(
                    f'aegis_http_requests_total{{method="{_escape_label_value(method)}",'
                    f'path="{_escape_label_value(path)}",status="{status}"}} {cnt}'
                )
            lines.extend([
                "# HELP aegis_http_request_latency_ms_sum Cumulative HTTP latency in milliseconds.",
                "# TYPE aegis_http_request_latency_ms_sum counter",
                f"aegis_http_request_latency_ms_sum {self.latency_ms_sum:.3f}",
                "# HELP aegis_http_request_latency_ms_count Number of timed HTTP requests.",
                "# TYPE aegis_http_request_latency_ms_count counter",
                f"aegis_http_request_latency_ms_count {self.latency_ms_count}",
                "# HELP http_request_duration_seconds HTTP request duration histogram in seconds.",
                "# TYPE http_request_duration_seconds histogram",
            ])
            for bound in _HTTP_DURATION_BUCKETS:
                lines.append(
                    f'http_request_duration_seconds_bucket{{le="{bound}"}} {self._http_bucket_counts[bound]}'
                )
            lines.append(f'http_request_duration_seconds_bucket{{le="+Inf"}} {self._http_duration_count}')
            lines.append(f"http_request_duration_seconds_sum {self._http_duration_sum_s:.6f}")
            lines.append(f"http_request_duration_seconds_count {self._http_duration_count}")

            lines.extend([
                "# HELP aegis_retrieval_duration_seconds Passage retrieval duration histogram in seconds.",
                "# TYPE aegis_retrieval_duration_seconds histogram",
            ])
            if not self._retrieval_count:
                for bound in _RETRIEVAL_DURATION_BUCKETS:
                    lines.append(f'aegis_retrieval_duration_seconds_bucket{{mode="none",le="{bound}"}} 0')
                lines.append('aegis_retrieval_duration_seconds_bucket{mode="none",le="+Inf"} 0')
                lines.append('aegis_retrieval_duration_seconds_sum{mode="none"} 0.000000')
                lines.append('aegis_retrieval_duration_seconds_count{mode="none"} 0')
            else:
                for mode in sorted(self._retrieval_count):
                    esc_mode = _escape_label_value(mode)
                    for bound in _RETRIEVAL_DURATION_BUCKETS:
                        cnt = self._retrieval_bucket_counts[mode][bound]
                        lines.append(f'aegis_retrieval_duration_seconds_bucket{{mode="{esc_mode}",le="{bound}"}} {cnt}')
                    lines.append(f'aegis_retrieval_duration_seconds_bucket{{mode="{esc_mode}",le="+Inf"}} {self._retrieval_count[mode]}')
                    lines.append(f'aegis_retrieval_duration_seconds_sum{{mode="{esc_mode}"}} {self._retrieval_sum_s[mode]:.6f}')
                    lines.append(f'aegis_retrieval_duration_seconds_count{{mode="{esc_mode}"}} {self._retrieval_count[mode]}')

            lines.extend([
                "# HELP aegis_llm_tokens_total Total LLM prompt and completion tokens observed.",
                "# TYPE aegis_llm_tokens_total counter",
            ])
            if not self._llm_tokens:
                lines.append('aegis_llm_tokens_total{provider="none",direction="prompt"} 0')
            else:
                for (prov, direction), tok in sorted(self._llm_tokens.items()):
                    lines.append(
                        f'aegis_llm_tokens_total{{provider="{_escape_label_value(prov)}",'
                        f'direction="{_escape_label_value(direction)}"}} {tok}'
                    )

            lines.extend([
                "# HELP aegis_cache_hits_total Total cache hit/miss lookups across Aegis subsystems.",
                "# TYPE aegis_cache_hits_total counter",
            ])
            if not self._cache_events:
                lines.append('aegis_cache_hits_total{cache="claim_lookup",outcome="hit"} 0')
                lines.append('aegis_cache_hits_total{cache="claim_lookup",outcome="miss"} 0')
            else:
                for (cname, outcome), cnt in sorted(self._cache_events.items()):
                    lines.append(
                        f'aegis_cache_hits_total{{cache="{_escape_label_value(cname)}",'
                        f'outcome="{_escape_label_value(outcome)}"}} {cnt}'
                    )

            lines.extend([
                "# HELP aegis_embedding_drift_psi Population Stability Index for live embedding distribution drift.",
                "# TYPE aegis_embedding_drift_psi gauge",
                f"aegis_embedding_drift_psi {self._embedding_drift_psi:.6f}",
            ])

        if self.cache is not None:
            lines.extend([
                "# HELP aegis_lru_cache_entries Current entries stored in TTL-LRU cache.",
                "# TYPE aegis_lru_cache_entries gauge",
                f"aegis_lru_cache_entries {len(self.cache)}",
                "# HELP aegis_lru_cache_hits_total Cache hit counter.",
                "# TYPE aegis_lru_cache_hits_total counter",
                f"aegis_lru_cache_hits_total {self.cache.hits}",
                "# HELP aegis_lru_cache_misses_total Cache miss counter.",
                "# TYPE aegis_lru_cache_misses_total counter",
                f"aegis_lru_cache_misses_total {self.cache.misses}",
            ])
        return "\n".join(lines) + "\n"


shared_claim_cache: ThreadSafeTTLLRUCache[str, Any] = ThreadSafeTTLLRUCache(maxsize=256, ttl_seconds=300.0)
metrics_collector = PrometheusMetricsCollector(cache=shared_claim_cache)
