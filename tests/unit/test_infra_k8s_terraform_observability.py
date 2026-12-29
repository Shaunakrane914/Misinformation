"""
Unit & contract tests for Project Aegis systems infrastructure:
  1. ThreadSafeTTLLRUCache (DSA O(1) eviction + OS RLock thread safety)
  2. BoundedAsyncWorkerPool (asyncio.Semaphore concurrency bound)
  3. FastAPI /ready & /metrics Prometheus OpenMetrics exposition
  4. Kubernetes Kustomize manifests (validated via kubectl kustomize)
  5. Terraform IaC HCL structure & variable consistency
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import time

from fastapi.testclient import TestClient
import pytest
import yaml

from backend.infrastructure.worker_pool_lru import (
    BoundedAsyncWorkerPool,
    ThreadSafeTTLLRUCache,
)
from backend.main import app

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_ttl_lru_eviction_expiry_and_thread_safety():
    cache: ThreadSafeTTLLRUCache[str, int] = ThreadSafeTTLLRUCache(maxsize=3, ttl_seconds=0.15)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("c", 3)
    assert cache.get("a") == 1  # promotes 'a' so 'b' becomes LRU
    cache.put("d", 4)
    assert cache.get("b") is None  # 'b' evicted cleanly
    assert cache.get("a") == 1 and cache.get("c") == 3 and cache.get("d") == 4

    time.sleep(0.2)
    assert cache.get("a") is None  # TTL expiry enforced

    conc_cache: ThreadSafeTTLLRUCache[int, int] = ThreadSafeTTLLRUCache(maxsize=64, ttl_seconds=5.0)

    def worker(offset: int) -> None:
        for i in range(100):
            k = (offset + i) % 80
            conc_cache.put(k, k * 2)
            _ = conc_cache.get(k)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(8)))

    assert len(conc_cache) <= 64
    assert conc_cache.hits > 0


def test_bounded_async_worker_pool_respects_concurrency_cap():
    pool = BoundedAsyncWorkerPool(max_concurrency=3, task_timeout_s=2.0)

    async def job(i: int) -> int:
        await asyncio.sleep(0.02)
        return i * i

    results = asyncio.run(pool.map([lambda i=i: job(i) for i in range(10)]))
    assert results == [i * i for i in range(10)]
    assert 1 <= pool.peak_active <= 3


def test_fastapi_readiness_and_prometheus_metrics():
    client = TestClient(app)
    r_health = client.get("/health")
    r_ready = client.get("/ready")
    assert r_health.status_code == 200 and r_health.json()["status"] == "ok"
    assert r_ready.status_code == 200 and r_ready.json()["ready"] is True

    r_metrics = client.get("/metrics")
    assert r_metrics.status_code == 200
    body = r_metrics.text
    assert "aegis_http_requests_total" in body
    assert "aegis_http_request_latency_ms_sum" in body
    assert "aegis_lru_cache_entries" in body
    assert "http_request_duration_seconds_bucket" in body
    assert "aegis_retrieval_duration_seconds_bucket" in body
    assert "aegis_llm_tokens_total" in body
    assert "aegis_cache_hits_total" in body
    assert "aegis_embedding_drift_psi" in body


def test_kubernetes_kustomize_manifests_valid_and_zero_sqlite_hpa_split_brain():
    k8s_dir = REPO_ROOT / "deploy" / "k8s"
    assert (k8s_dir / "kustomization.yaml").exists()
    assert (k8s_dir / "postgres-statefulset.yaml").exists()

    cm = yaml.safe_load((k8s_dir / "configmap.yaml").read_text(encoding="utf-8"))
    hpa = yaml.safe_load((k8s_dir / "hpa.yaml").read_text(encoding="utf-8"))
    dep = yaml.safe_load((k8s_dir / "deployment.yaml").read_text(encoding="utf-8"))

    # Explicitly prevent SQLite-with-HPA split-brain when HPA scales >= 2 replicas
    assert hpa["spec"]["minReplicas"] >= 2
    assert "SQLITE_DB_PATH" not in cm.get("data", {}), "SQLITE_DB_PATH must not be configured alongside multi-replica HPA"
    assert cm["data"].get("DATABASE_BACKEND") == "postgresql"
    assert cm["data"].get("POSTGRES_HOST")

    pod_spec = dep["spec"]["template"]["spec"]
    assert pod_spec["securityContext"]["runAsNonRoot"] is True
    c0 = pod_spec["containers"][0]
    assert c0["livenessProbe"]["httpGet"]["path"] == "/api/healthz"
    assert c0["readinessProbe"]["httpGet"]["path"] == "/api/readyz"
    assert dep["spec"]["template"]["metadata"]["annotations"]["prometheus.io/scrape"] == "true"

    kubectl = shutil.which("kubectl")
    if kubectl:
        proc = subprocess.run([kubectl, "kustomize", str(k8s_dir)], capture_output=True, text=True, timeout=20)
        assert proc.returncode == 0, proc.stderr
        rendered = [doc for doc in yaml.safe_load_all(proc.stdout) if doc]
        kinds = {doc["kind"] for doc in rendered}
        assert {
            "Namespace", "ConfigMap", "StatefulSet", "Deployment",
            "Service", "HorizontalPodAutoscaler", "PodDisruptionBudget",
        } <= kinds
        for doc in rendered:
            if doc["kind"] == "ConfigMap":
                assert "SQLITE_DB_PATH" not in doc.get("data", {})


def test_claim_cache_hit_and_invalidation_on_status_update():
    from backend.db import database as db
    from backend.infrastructure.worker_pool_lru import shared_claim_cache

    row = db.insert_claim("cache_test_hash_001", "Cache test claim text", "cache test claim text")
    cid = row["id"]
    client = TestClient(app)

    hits_before = shared_claim_cache.hits
    r1 = client.get(f"/api/claims/{cid}")
    assert r1.status_code == 200 and r1.json()["status"] == "pending"
    r2 = client.get(f"/api/claims/{cid}")
    assert r2.status_code == 200 and r2.json()["status"] == "pending"
    assert shared_claim_cache.hits > hits_before

    # Updating status must invalidate cached claim immediately
    db.update_claim_status(cid, "in_progress")
    r3 = client.get(f"/api/claims/{cid}")
    assert r3.status_code == 200 and r3.json()["status"] == "in_progress"


def test_bounded_dns_cache_and_deep_reader_cache_eviction():
    from backend.infrastructure.acquisition.security import url_validator
    from backend.services.research.deep_reader import DeepReader

    url_validator.clear_dns_cache()
    cap = url_validator._DNS_CACHE_MAXSIZE
    for i in range(cap + 50):
        url_validator._dns_cache_set(f"host-{i}.example.test", True, "", time.monotonic() + 60.0)
    assert len(url_validator._DNS_CACHE) <= cap
    url_validator.clear_dns_cache()

    reader = DeepReader(cache_ttl_seconds=60, max_cache_entries=4)
    for i in range(10):
        reader._cache_put((f"https://example.test/{i}", 12000), {"status": "success", "markdown": "ok"}, time.monotonic())
    assert len(reader._cache) == 4


def test_synthetic_embedding_drift_detection_exposed_on_api_and_metrics():
    import numpy as np
    from backend.services.research.drift_monitor import embedding_drift_monitor

    rng = np.random.default_rng(7)
    ref_base = np.zeros(32, dtype=np.float32)
    ref_base[0] = 1.0
    ref_vecs = [ref_base + 0.05 * rng.standard_normal(32).astype(np.float32) for _ in range(40)]

    # Shifted live cluster orthogonal to reference
    live_base = np.zeros(32, dtype=np.float32)
    live_base[1] = 1.0
    live_vecs = [live_base + 0.05 * rng.standard_normal(32).astype(np.float32) for _ in range(40)]

    embedding_drift_monitor.reset()
    embedding_drift_monitor.set_reference(ref_vecs)
    embedding_drift_monitor.record_batch(live_vecs)

    client = TestClient(app)
    r_drift = client.get("/api/system/drift")
    assert r_drift.status_code == 200
    body = r_drift.json()
    assert body["status"] == "SIGNIFICANT_DRIFT"
    assert body["psi"] >= 0.25
    assert body["cosine_centroid_shift"] >= 0.5

    r_metrics = client.get("/metrics")
    assert "aegis_embedding_drift_psi " in r_metrics.text
    embedding_drift_monitor.reset()


def test_structured_json_logging_request_id_and_otel_trace_span():
    import json
    import logging
    from backend.core.telemetry import (
        JsonLogFormatter,
        RequestIDLogFilter,
        clear_recorded_spans,
        enable_span_recording,
        get_recorded_spans,
        request_id_var,
        trace_span,
    )

    token = request_id_var.set("req-trace-abc-123")
    try:
        record = logging.LogRecord("aegis.test", logging.INFO, __file__, 10, "hello %s", ("world",), None)
        assert RequestIDLogFilter().filter(record) is True
        formatted = json.loads(JsonLogFormatter().format(record))
        assert formatted["request_id"] == "req-trace-abc-123"
        assert formatted["message"] == "hello world"

        enable_span_recording(True)
        clear_recorded_spans()
        with trace_span("unit.test.span", {"component": "observability"}):
            pass
        spans = get_recorded_spans()
        assert len(spans) == 1
        assert spans[0]["name"] == "unit.test.span"
        assert spans[0]["attributes"]["aegis.request_id"] == "req-trace-abc-123"
        assert spans[0]["status"] == "OK"
    finally:
        enable_span_recording(False)
        request_id_var.reset(token)


def test_terraform_hcl_structure_and_zero_secrets():
    tf_dir = REPO_ROOT / "infra" / "terraform"
    for fname in ("versions.tf", "variables.tf", "main.tf", "outputs.tf", "terraform.tfvars.example"):
        p = tf_dir / fname
        assert p.exists(), f"Missing Terraform file: {fname}"
        txt = p.read_text(encoding="utf-8")
        assert txt.count("{") == txt.count("}"), f"Unbalanced braces in {fname}"
        assert "AIza" not in txt and "sk-" not in txt

    main_txt = (tf_dir / "main.tf").read_text(encoding="utf-8")
    for required_res in (
        'resource "kubernetes_namespace_v1"',
        'resource "kubernetes_config_map_v1"',
        'resource "kubernetes_deployment_v1"',
        'resource "kubernetes_service_v1"',
        'resource "kubernetes_horizontal_pod_autoscaler_v2"',
    ):
        assert required_res in main_txt
