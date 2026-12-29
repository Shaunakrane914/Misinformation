"""Wave 2 TDD regressions: Auth boundaries, rate limiting, SSRF elimination,
Prometheus /metrics hardening, FastAPI lifecycle/validation, and K8s/Terraform IaC."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


# ── 1. AEGIS-P0-005: Fail-Closed Operator Auth on Costly / Internal Endpoints ─

@pytest.mark.parametrize("method, path, payload", [
    ("POST", "/api/gemini", {"prompt": "hello"}),
    ("POST", "/.netlify/functions/gemini", {"prompt": "hello"}),
    ("POST", "/api/defense/generate", {"rumor_text": "test rumor"}),
    ("POST", "/api/agent-reach/debug", {"query": "Tesla", "domain": "financial"}),
    ("GET", "/api/dashboard/debug", None),
    ("GET", "/api/research/replay/dossiers", None),
    ("GET", "/api/replay/dossiers", None),
])
def test_privileged_endpoints_require_operator_auth(monkeypatch, method, path, payload):
    from backend.main import app
    from backend.api import security

    client = TestClient(app)

    # Unconfigured token -> 503 fail-closed
    monkeypatch.setattr(security.settings, "admin_api_token", None)
    resp_503 = client.request(method, path, json=payload) if payload is not None else client.request(method, path)
    assert resp_503.status_code == 503, f"{method} {path} should fail closed with 503 when token unset"

    # Configured token, missing / wrong header -> 401
    monkeypatch.setattr(security.settings, "admin_api_token", "wave2-secret-token")
    for bad_auth in (None, "Bearer wrong-token", "Basic wave2-secret-token"):
        headers = {"Authorization": bad_auth} if bad_auth else {}
        resp_401 = (
            client.request(method, path, json=payload, headers=headers)
            if payload is not None
            else client.request(method, path, headers=headers)
        )
        assert resp_401.status_code == 401, f"{method} {path} rejected bad auth {bad_auth!r}"
        assert "wave2-secret-token" not in resp_401.text


def test_get_replay_reexecute_disallows_refetch_verification():
    from backend.main import app

    client = TestClient(app)
    resp = client.get("/api/research/replay/reexecute/R-2026-ANY?mode=refetch_verification")
    assert resp.status_code == 405
    assert "POST" in resp.headers.get("allow", "")


# ── 2. Cat 07.09: Bounded Inbound Per-IP Rate Limiter ────────────────────────

def test_inbound_rate_limiter_enforces_quota_and_bounds_memory():
    from backend.api.rate_limit import BoundedIPRateLimiter

    limiter = BoundedIPRateLimiter(max_requests=3, window_seconds=60.0, max_tracked_ips=4)
    for _ in range(3):
        allowed, retry_after = limiter.allow("203.0.113.10", bucket="default")
        assert allowed is True
        assert retry_after == 0
    allowed, retry_after = limiter.allow("203.0.113.10", bucket="default")
    assert allowed is False
    assert retry_after >= 1

    # Bounded IP table must never grow past max_tracked_ips
    for idx in range(20):
        limiter.allow(f"198.51.100.{idx}", bucket="default")
    assert len(limiter) <= 4


# ── 3. AEGIS-P0-006: Zero Raw Unhardened HTTP Calls in Acquisition/Services ──

def test_ast_zero_raw_requests_or_urlopen_outside_network_and_llm():
    offenders = []
    allowed_prefixes = (
        "backend/infrastructure/acquisition/network/",
        "backend/infrastructure/llm/",
    )
    for py_path in sorted((REPO_ROOT / "backend").rglob("*.py")):
        rel = py_path.relative_to(REPO_ROOT).as_posix()
        if any(rel.startswith(prefix) for prefix in allowed_prefixes):
            continue
        tree = ast.parse(py_path.read_text(encoding="utf-8", errors="ignore"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            call_name = ""
            if isinstance(fn, ast.Attribute):
                if isinstance(fn.value, ast.Name):
                    call_name = f"{fn.value.id}.{fn.attr}"
                elif isinstance(fn.value, ast.Attribute):
                    root = getattr(fn.value.value, "id", "?")
                    call_name = f"{root}.{fn.value.attr}.{fn.attr}"
            if any(
                bad in call_name
                for bad in ("requests.get", "requests.post", "requests.request", "urlopen")
            ):
                offenders.append(f"{rel}:{node.lineno} -> {call_name}")
    assert offenders == [], f"Unhardened direct HTTP calls found: {offenders}"


def test_legacy_scraper_read_uses_fetch_public_http(monkeypatch):
    from backend.services import agent_reach_scraper
    from backend.infrastructure.acquisition.network.http import BoundedHTTPResponse

    calls = []

    def fake_fetch(url, **kwargs):
        calls.append((url, kwargs))
        return BoundedHTTPResponse(
            body=b"# Safe Title\n" + b"Body content " * 20,
            endpoint=url,
            status_code=200,
            content_type="text/plain",
            headers={},
            latency_ms=5,
            attempts=1,
        )

    monkeypatch.setattr(agent_reach_scraper, "fetch_public_http", fake_fetch)
    monkeypatch.setattr("backend.services.url_validator.validate_url_safe", lambda u: (True, "ok"))
    scraper = agent_reach_scraper.AgentReachScraper()
    res = scraper.read_article_markdown("https://example.org/story")
    assert res["status"] == "success"
    assert len(calls) == 1
    assert calls[0][1].get("max_bytes", 0) > 0


# ── 4. AEGIS-P0-007: Prometheus /metrics Escaping & Cardinality Cap ──────────

def test_prometheus_metrics_escapes_labels_and_caps_cardinality():
    from backend.infrastructure.worker_pool_lru import PrometheusMetricsCollector

    collector = PrometheusMetricsCollector(max_series=10)
    collector.observe_http("GET", '/evil"\nfake_metric{a="1"} 999', 404, 1.2)
    text = collector.render_openmetrics()
    assert "\nfake_metric{" not in text
    assert '\\"' in text and "\\n" in text

    for idx in range(50):
        collector.observe_http("GET", f"/unique-path-{idx}", 200, 0.5)
    assert len(collector.request_counts) <= 11  # max_series + overflow bucket


def test_metrics_middleware_normalizes_unmatched_404_paths():
    from backend.main import app
    from backend.infrastructure.worker_pool_lru import metrics_collector

    client = TestClient(app)
    probe = '/does-not-exist-probe-"injection"'
    resp = client.get(probe)
    assert resp.status_code == 404
    metrics_text = client.get("/metrics").text
    assert "does-not-exist-probe" not in metrics_text
    assert 'path="__unmatched__"' in metrics_text


# ── 5. AEGIS-P2-010: Lifecycle, Routes, Validation, Settings & Explain-Claim ─

def test_main_uses_lifespan_and_valid_routes():
    from backend.main import app

    main_src = (REPO_ROOT / "backend" / "main.py").read_text(encoding="utf-8")
    assert "@app.on_event(" not in main_src, "Replace deprecated @app.on_event with lifespan"
    assert "/dashboard.css" not in main_src, "Remove broken /dashboard.css route"
    assert "realpath" in main_src, "serve_static_root must use os.path.realpath"

    client = TestClient(app)
    for route in ("/benchmark", "/investigator-agent", "/research-agent"):
        r = client.get(route)
        assert r.status_code == 200, f"Extensionless route {route} should return 200"


def test_claims_validation_bounds_and_explain_claim_fixed():
    from backend.main import app

    client = TestClient(app)
    assert client.get("/api/claims?limit=500").status_code == 422
    assert client.post("/api/claims/verify", json={"claim_text": "x" * 10001}).status_code == 422

    # POST /api/explain-claim must not crash with AttributeError
    exp_resp = client.post("/api/explain-claim", json={"claim": "Test claim for explanation", "verdict": "Unverified"})
    assert exp_resp.status_code == 200
    body = exp_resp.json()
    assert "explanation" in body
    assert "Unable to generate explanation right now" not in body["explanation"]


def test_settings_splits_comma_origins_and_respects_disable_dotenv(monkeypatch):
    from backend.core.settings import Settings

    s = Settings(allowed_origins="https://aegis-protocol-110.pages.dev, http://localhost:8000 ")
    assert s.allowed_origins == ["https://aegis-protocol-110.pages.dev", "http://localhost:8000"]

    monkeypatch.setenv("AEGIS_DISABLE_DOTENV", "1")
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    s_iso = Settings(_env_file=None)
    assert s_iso.supabase_url is None


# ── 6. AEGIS-P1-012: Kubernetes & Terraform Manifest Hardening ───────────────

def test_k8s_and_terraform_manifests_hardened():
    dep = yaml.safe_load((REPO_ROOT / "deploy" / "k8s" / "deployment.yaml").read_text(encoding="utf-8"))
    cm = yaml.safe_load((REPO_ROOT / "deploy" / "k8s" / "configmap.yaml").read_text(encoding="utf-8"))
    c0 = dep["spec"]["template"]["spec"]["containers"][0]

    if "SQLITE_DB_PATH" in cm.get("data", {}):
        assert dep["spec"]["replicas"] == 1
    else:
        assert cm["data"].get("DATABASE_BACKEND") == "postgresql"
        assert dep["spec"]["replicas"] >= 2
    assert c0["livenessProbe"]["httpGet"]["path"] == "/api/healthz"
    assert c0["readinessProbe"]["httpGet"]["path"] == "/api/readyz"
    env_from = c0["envFrom"]
    assert any(
        isinstance(e, dict) and e.get("secretRef", {}).get("name") == "aegis-api-secrets"
        for e in env_from
    )
    assert cm["data"].get("ALLOWED_ORIGIN") and cm["data"]["ALLOWED_ORIGIN"] != "*"

    tf_main = (REPO_ROOT / "infra" / "terraform" / "main.tf").read_text(encoding="utf-8")
    assert "secret_ref" in tf_main
    assert "ALLOWED_ORIGIN" in tf_main
    assert "/api/healthz" in tf_main and "/api/readyz" in tf_main
    assert "kubernetes_pod_disruption_budget_v1" in tf_main
    assert 'drop = ["ALL"]' in tf_main or 'drop = [ "ALL" ]' in tf_main
