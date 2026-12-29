"""Reproducible Concurrent Async HTTP Load Benchmark for Aegis Protocol API.

Uses `httpx.AsyncClient` with FastAPI's ASGI transport (zero external network calls;
background claim worker stubbed deterministically) to benchmark real HTTP middleware,
routing, Pydantic validation, SQLite ingestion, Prometheus OpenMetrics rendering, and
rate-limiter 429 behavior at 25 and 50 concurrent workers.

Outputs verified JSON metrics to `docs/evaluation/results/http_load_benchmark.json`.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Any, Dict, List
from unittest.mock import patch

import httpx
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _percentiles(latencies_ms: List[float]) -> Dict[str, float]:
    if not latencies_ms:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "mean_ms": 0.0}
    arr = np.asarray(latencies_ms, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 2),
        "p95_ms": round(float(np.percentile(arr, 95)), 2),
        "p99_ms": round(float(np.percentile(arr, 99)), 2),
        "mean_ms": round(float(arr.mean()), 2),
    }


async def _run_endpoint_wave(
    client: httpx.AsyncClient,
    *,
    concurrency: int,
    requests_per_worker: int,
    endpoint: str,
    method: str = "GET",
    payload_factory=None,
) -> Dict[str, Any]:
    latencies: List[float] = []
    statuses: Counter[int] = Counter()
    errors = 0

    async def worker(worker_idx: int) -> None:
        nonlocal errors
        for i in range(requests_per_worker):
            t0 = time.perf_counter()
            try:
                if method == "POST":
                    resp = await client.post(endpoint, json=payload_factory(worker_idx, i))
                else:
                    resp = await client.get(endpoint)
                statuses[resp.status_code] += 1
            except Exception:
                errors += 1
            finally:
                latencies.append((time.perf_counter() - t0) * 1000.0)

    t_start = time.perf_counter()
    await asyncio.gather(*(worker(w) for w in range(concurrency)))
    wall_s = max(1e-6, time.perf_counter() - t_start)
    total_reqs = concurrency * requests_per_worker
    non_2xx = sum(cnt for code, cnt in statuses.items() if not (200 <= code < 300)) + errors
    return {
        "endpoint": f"{method} {endpoint}",
        "concurrency": concurrency,
        "total_requests": total_reqs,
        "wall_seconds": round(wall_s, 3),
        "rps": round(total_reqs / wall_s, 1),
        "status_codes": {str(k): v for k, v in sorted(statuses.items())},
        "error_rate_pct": round((non_2xx / total_reqs) * 100.0, 2),
        **_percentiles(latencies),
    }


async def _run_benchmark(concurrencies: List[int], requests_per_worker: int) -> Dict[str, Any]:
    import logging as _logging

    with tempfile.TemporaryDirectory(prefix="aegis-load-bench-") as tmpdir:
        os.environ["AEGIS_DISABLE_DOTENV"] = "1"
        os.environ["SUPABASE_URL"] = ""
        os.environ["SUPABASE_KEY"] = ""
        os.environ["SUPABASE_SERVICE_ROLE_KEY"] = ""
        os.environ["AEGIS_MOCK_LLM"] = "true"
        os.environ["AEGIS_ENV"] = "test"
        os.environ["ENVIRONMENT"] = "test"
        os.environ["RSS_INGESTION_ENABLED"] = "false"
        os.environ["AEGIS_RATE_LIMIT_ENABLED"] = "false"
        os.environ["SQLITE_DB_PATH"] = str(Path(tmpdir) / "load_bench.db")

        from backend.api import claims as claims_api
        from backend.api.rate_limit import inbound_rate_limiter
        from backend.db import database as db
        from backend.main import app

        _logging.getLogger().setLevel(_logging.WARNING)
        _logging.getLogger("httpx").setLevel(_logging.WARNING)
        _logging.getLogger("backend").setLevel(_logging.WARNING)

        db.supabase = None
        db.SQLITE_DB_PATH = os.environ["SQLITE_DB_PATH"]
        db._init_sqlite_db()

        async def _noop_process_claim(_claim_id: str) -> None:
            return None

        transport = httpx.ASGITransport(app=app)
        results: Dict[str, Any] = {}

        with patch.object(claims_api, "process_claim", side_effect=_noop_process_claim):
            async with httpx.AsyncClient(transport=transport, base_url="http://aegis.local") as client:
                # Warmup
                await client.get("/api/healthz")

                for conc in concurrencies:
                    wave: Dict[str, Any] = {}
                    wave["healthz"] = await _run_endpoint_wave(
                        client, concurrency=conc, requests_per_worker=requests_per_worker, endpoint="/api/healthz"
                    )
                    wave["claims_submit"] = await _run_endpoint_wave(
                        client,
                        concurrency=conc,
                        requests_per_worker=requests_per_worker,
                        endpoint="/api/claims/submit",
                        method="POST",
                        payload_factory=lambda w, i, c=conc: {
                            "claim_text": f"Load benchmark claim concurrency={c} worker={w} iter={i} verified payload."
                        },
                    )
                    wave["metrics"] = await _run_endpoint_wave(
                        client, concurrency=conc, requests_per_worker=requests_per_worker, endpoint="/metrics"
                    )
                    results[f"concurrency_{conc}"] = wave

                # Dedicated rate-limit 429 burst verification (limit=20 RPM, send 35 burst requests)
                inbound_rate_limiter.reset()
                os.environ["AEGIS_RATE_LIMIT_ENABLED"] = "true"
                os.environ["AEGIS_API_RPM"] = "20"
                try:
                    rl_wave = await _run_endpoint_wave(
                        client,
                        concurrency=35,
                        requests_per_worker=1,
                        endpoint="/api/claims/submit",
                        method="POST",
                        payload_factory=lambda w, i: {
                            "claim_text": f"Rate limit burst probe claim worker={w} iter={i}."
                        },
                    )
                finally:
                    os.environ["AEGIS_RATE_LIMIT_ENABLED"] = "false"
                    inbound_rate_limiter.reset()

        return {
            "benchmark": "aegis_concurrent_async_http_load",
            "transport": "httpx.AsyncClient + FastAPI ASGITransport (deterministic offline DB + stubbed background worker)",
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "requests_per_worker": requests_per_worker,
            "concurrencies": concurrencies,
            "waves": results,
            "rate_limit_verification": {
                "configured_rpm_limit": 20,
                "burst_requests": rl_wave["total_requests"],
                "status_codes": rl_wave["status_codes"],
                "http_200_count": int(rl_wave["status_codes"].get("200", 0)),
                "http_429_count": int(rl_wave["status_codes"].get("429", 0)),
                "enforced_cleanly": int(rl_wave["status_codes"].get("429", 0)) == 15
                and int(rl_wave["status_codes"].get("200", 0)) == 20,
            },
        }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--concurrencies", default="25,50", help="Comma-separated concurrency levels")
    parser.add_argument("--requests-per-worker", type=int, default=6, help="Requests per worker per endpoint")
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "docs" / "evaluation" / "results" / "http_load_benchmark.json",
    )
    args = parser.parse_args(argv)
    concurrencies = [int(x.strip()) for x in args.concurrencies.split(",") if x.strip()]
    report = asyncio.run(_run_benchmark(concurrencies, args.requests_per_worker))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
