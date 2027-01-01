"""
FastAPI Backend for Aegis Protocol — Multi-Agent Threat Intelligence & Verification
=====================================================================================

v3.7.0 — Modular APIRouter Architecture
- Deconstructed domain routing across backend/api/ (claims, agent_reach, threat_lab, agents, system)
- Synchronous 5-section Truth Dossier verification endpoint (/api/claims/verify)
- Domain-specialized Omni-Channel scraper endpoint (/api/agent-reach/omni-scan)
- Enhanced Scout market catalyst & short attack correlation (/api/scout/analyze)
- Full 7-agent telemetry and capability matrix (/api/system/agents)
- Interactive OpenAPI Swagger UI with pre-populated examples
"""

import os
import time
import uuid
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
try:
    import orjson as _orjson
    from fastapi.responses import ORJSONResponse as _ORJSONResponse

    class _DEFAULT_RESPONSE_CLASS(_ORJSONResponse):
        def render(self, content) -> bytes:
            try:
                return _orjson.dumps(
                    content, option=_orjson.OPT_NON_STR_KEYS | _orjson.OPT_SERIALIZE_NUMPY
                )
            except TypeError as exc:
                if "surrogate" not in str(exc).lower():
                    raise
                import json as _json
                return _json.dumps(
                    content, ensure_ascii=True, separators=(",", ":"), allow_nan=False, default=str
                ).encode("utf-8")
except ImportError:
    _DEFAULT_RESPONSE_CLASS = JSONResponse
from dotenv import load_dotenv

from backend import __version__
from backend.api.rate_limit import inbound_rate_limiter
from backend.core.telemetry import configure_logging, request_id_var, trace_span
from backend.infrastructure.worker_pool_lru import metrics_collector

if os.getenv("AEGIS_DISABLE_DOTENV", "").strip().lower() not in {"1", "true", "yes"}:
    load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = REPO_ROOT / "frontend"

# Configure structured logging
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format='ts=%(asctime)s level=%(levelname)s logger=%(name)s msg="%(message)s"',
    datefmt='%Y-%m-%d %H:%M:%S',
    encoding='utf-8'
)
configure_logging()
logger = logging.getLogger(__name__)

# ── OpenAPI Tags & Metadata ───────────────────────────────────────────────────
tags_metadata = [
    {
        "name": "Claims & Verification",
        "description": "Multi-agent epistemic truth verification, evidence extraction, and synchronous Truth Dossier generation.",
    },
    {
        "name": "Scout Agent (Financial Intelligence)",
        "description": "Stock price drop detection, market volatility z-scores, social media catalyst extraction, and coordinated short-attack correlation.",
    },
    {
        "name": "BrandShield Agent (Brand Defense)",
        "description": "Cross-platform review pattern screening, counterfeit product identification, and brand smear campaign forensics.",
    },
    {
        "name": "Personal Watch Agent (VIP Protection)",
        "description": "High-profile individual protection, audio/video deepfake marker detection, impersonation scanning, and doxxing alerts.",
    },
    {
        "name": "Trending & Contagion Agent",
        "description": "Viral narrative tracking, multi-channel acceleration modeling, and crisis response statement generation.",
    },
    {
        "name": "Agent Reach (Omni-Channel Scrapers)",
        "description": "Zero-cost scraper fabric across Reddit, Twitter/X, YouTube, News Wires, and Jina Reader.",
    },
    {
        "name": "Threat Intelligence Lab",
        "description": "Empirical threat analytics: token frequency analysis, narrative blast radius, and Byzantine fault-tolerant consensus.",
    },
    {
        "name": "War Room & Incident Response",
        "description": "Real-time threat feed and automated crisis mitigation deployment.",
    },
    {
        "name": "System & Telemetry",
        "description": "Agent health checks, system status, and capability inventories.",
    },
]

_background_tasks: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("=" * 80)
    logger.info("[FastAPI] Aegis Protocol API v%s — STARTING (Modular Architecture)", __version__)
    logger.info(f"[FastAPI] Supabase URL: {settings.supabase_url or 'NOT SET (Using Local SQLite)'}")
    logger.info("[FastAPI] Agents: ClaimIngestion | Research | Investigator | Trending | Scout | BrandShield | PersonalWatch")
    if settings.environment == "production" and "*" in settings.allowed_origins:
        logger.warning(
            "[Security] Production environment running with wildcard CORS ('*'). "
            "Configure ALLOWED_ORIGIN in production deployment."
        )
    logger.info("=" * 80)

    # Recover any stale in_progress claim leases left behind by an abrupt restart
    try:
        from backend.workers.claim_worker import recover_stale_claim_jobs
        recovered = recover_stale_claim_jobs()
        if recovered:
            logger.info("[Startup] Recovered %d stale claim job(s) from prior run", len(recovered))
    except Exception as e:
        logger.warning(f"[Startup] Failed to recover stale claim leases: {e}")

    # Warm dashboard cache
    try:
        from backend.services.dashboard_loader import get_dashboard_claims_rotating
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None,
            lambda: get_dashboard_claims_rotating(
                n=15, ttl_seconds=int(os.getenv("DASHBOARD_TTL", "300"))
            )
        )
        logger.info("[Startup] Dashboard cache warmed")
    except Exception as e:
        logger.warning(f"[Startup] Failed to warm dashboard cache: {e}")

    from backend.api.research_jobs import worker
    task = asyncio.create_task(worker(), name="research-queue")
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    # Start RSS ingestion background loop
    if os.getenv("RSS_INGESTION_ENABLED", "true").lower() != "false":
        from backend.services.rss_ingestion import rss_ingestion_loop
        task = asyncio.create_task(rss_ingestion_loop(), name="rss-ingestion")
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
        logger.info("[FastAPI] RSS ingestion loop scheduled (15 min interval)")

    try:
        yield
    finally:
        for task in tuple(_background_tasks):
            task.cancel()
        if _background_tasks:
            await asyncio.gather(*tuple(_background_tasks), return_exceptions=True)
            _background_tasks.clear()
        logger.info("=" * 80)
        logger.info("[FastAPI] Aegis Protocol API — SHUTTING DOWN")
        logger.info("=" * 80)


# ── App Initialization ───────────────────────────────────────────────────────
app = FastAPI(
    title="Aegis Protocol — Multi-Agent Intelligence API",
    description="""
### Real-Time Misinformation Detection, Market Threat Defense & Forensic Truth Dossier

Aegis Protocol orchestrates a deterministic evidence pipeline with 7 specialized domain modules and multi-channel scraping fabric:
- **ClaimIngestionAgent**: Cryptographic hash normalization and deduplication.
- **ResearchAgent**: Multi-source evidence gathering with dynamic Gemini rotation and AgentReach.
- **InvestigatorAgent**: Stance classification, Bayesian evidence matrix, and contradiction detection.
- **TrendingAgent**: Viral narrative velocity tracking and crisis response generation.
- **ScoutAgent**: Stock drop anomaly detection, Yahoo Finance telemetry, and short-seller attack correlation.
- **BrandShieldAgent**: E-commerce counterfeit detection and review pattern screening.
- **PersonalWatchAgent**: High-profile VIP protection, audio/video deepfake analysis, and impersonation detection.
- **AgentReach Scraper**: Multi-platform scraper fabric spanning Reddit, Twitter/X, YouTube, Google News, and Jina Reader.
""",
    version=__version__,
    openapi_tags=tags_metadata,
    lifespan=lifespan,
    default_response_class=_DEFAULT_RESPONSE_CLASS,
)

from backend.core.settings import settings

# ── Middleware ───────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    # Browsers reject credentialed CORS with a wildcard origin.  Public local
    # development may use "*", but credentials are enabled only for an
    # explicit origin allowlist.
    allow_credentials="*" not in settings.allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=500)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

_EXPENSIVE_PREFIXES = (
    "/api/claims/verify",
    "/api/scout/analyze",
    "/api/brandshield/scan",
    "/api/personal/scan",
    "/api/personal-watch/scan",
    "/api/trending/scan",
    "/api/agent-reach/",
)


def _rate_limit_enabled() -> bool:
    raw = os.getenv("AEGIS_RATE_LIMIT_ENABLED")
    if raw is not None and raw.strip() != "":
        return raw.strip().lower() in {"1", "true", "yes"}
    return not settings.is_test_environment


@app.middleware("http")
async def request_logger(request: Request, call_next):
    rid = request.headers.get("X-Request-ID") or str(uuid.uuid4())
    path = request.url.path
    rid_token = request_id_var.set(rid)

    try:
        if _rate_limit_enabled() and path.startswith("/api/") and path not in {"/api/healthz", "/api/readyz"}:
            client_ip = (request.headers.get("CF-Connecting-IP") or (request.client.host if request.client else "unknown"))
            is_expensive = request.method == "POST" and any(path.startswith(p) for p in _EXPENSIVE_PREFIXES)
            bucket = "expensive" if is_expensive else "api"
            limit = int(os.getenv("AEGIS_EXPENSIVE_RPM", "30")) if is_expensive else int(os.getenv("AEGIS_API_RPM", "180"))
            allowed, retry_after = inbound_rate_limiter.allow(client_ip, bucket=bucket, max_requests=limit)
            if not allowed:
                metrics_collector.observe_http(request.method, "__rate_limited__", 429, 0.0)
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded; please retry shortly."},
                    headers={"Retry-After": str(retry_after), "X-Request-ID": rid},
                )

        start = time.perf_counter()
        with trace_span("http.request", {"http.method": request.method, "http.target": path}):
            response = await call_next(request)
        duration = (time.perf_counter() - start) * 1000.0
        route = request.scope.get("route")
        route_path = getattr(route, "path", None)
        if not route_path or route_path == "/{filename:path}" and response.status_code == 404:
            metric_path = "__unmatched__"
        else:
            metric_path = route_path
        metrics_collector.observe_http(request.method, metric_path, response.status_code, duration)
        logger.info(
            f"[HTTP] rid={rid} method={request.method} path={metric_path} "
            f"status={response.status_code} duration_ms={duration:.1f}"
        )
        response.headers["X-Request-ID"] = rid
        return response
    finally:
        request_id_var.reset(rid_token)


# ── Register Modular API Routers ─────────────────────────────────────────────
try:
    from backend.api import all_routers
    for domain_router in all_routers:
        app.include_router(domain_router)
    logger.info(f"[FastAPI] Registered {len(all_routers)} domain routers successfully")
except (ImportError, ModuleNotFoundError):
    from api import all_routers
    for domain_router in all_routers:
        app.include_router(domain_router)


# ── Liveness / Readiness Probe ───────────────────────────────────────────────
_START_TIME = time.time()


@app.get("/health", tags=["System"], summary="Liveness Probe")
async def health_check():
    """
    Lightweight liveness probe for Render, Kubernetes, Cloudflare Pages, and uptime monitors.
    Returns version, status, and uptime in seconds.
    """
    return {
        "status": "ok",
        "version": __version__,
        "uptime_seconds": round(time.time() - _START_TIME, 1),
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }


@app.get("/ready", tags=["System"], summary="Kubernetes Readiness Probe")
async def readiness_check():
    """Kubernetes readiness check verifying application routers, settings, and capabilities."""
    from backend.api.system import readyz
    detail = await readyz()
    return {
        "ready": detail.get("status") == "ready",
        "version": __version__,
        "routers": len(app.routes),
        "mode": detail.get("mode"),
        "operation_summary": detail.get("operation_summary"),
    }


@app.get("/metrics", tags=["System"], summary="Prometheus OpenMetrics Endpoint", response_class=PlainTextResponse)
async def prometheus_metrics():
    """Expose request throughput, latency sums, and TTL-LRU cache telemetry for Prometheus."""
    return PlainTextResponse(
        content=metrics_collector.render_openmetrics(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


# ── Frontend HTML Page Routes ────────────────────────────────────────────────
def _frontend_file(name: str) -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / name))


@app.get("/")
@app.get("/index.html")
async def root():
    return _frontend_file("index.html")


@app.get("/launch-video", tags=["Media & Teaser"])
@app.get("/teaser", tags=["Media & Teaser"])
async def serve_launch_video():
    video_page = REPO_ROOT / "docs/showcase/composition/index.html"
    if not video_page.exists():
        video_page = REPO_ROOT / "brag-output/composition/index.html"
    if video_page.exists():
        return FileResponse(str(video_page))
    return _frontend_file("index.html")


@app.get("/dashboard")
@app.get("/dashboard.html")
async def dashboard_page():
    return _frontend_file("dashboard.html")


@app.get("/agents")
@app.get("/agents.html")
async def agents_page():
    return _frontend_file("agents.html")


@app.get("/about")
@app.get("/about.html")
async def about_page():
    return _frontend_file("about.html")


@app.get("/submit")
@app.get("/submit.html")
async def submit_page():
    return _frontend_file("submit.html")


@app.get("/status")
@app.get("/status.html")
async def status_page():
    return _frontend_file("status.html")


@app.get("/changelog")
@app.get("/changelog.html")
async def changelog_page():
    return _frontend_file("changelog.html")


@app.get("/benchmark")
@app.get("/benchmark.html")
async def benchmark_page():
    return _frontend_file("benchmark.html")


@app.get("/investigator-agent")
@app.get("/investigator-agent.html")
async def investigator_agent_page():
    return _frontend_file("investigator-agent.html")


@app.get("/research-agent")
@app.get("/research-agent.html")
async def research_agent_page():
    return _frontend_file("research-agent.html")


@app.get("/trending-agent")
@app.get("/trending-agent.html")
async def trending_agent_page():
    return _frontend_file("trending-agent.html")


@app.get("/scout-agent")
@app.get("/scout-agent.html")
async def scout_agent_page():
    return _frontend_file("scout-agent.html")


@app.get("/personal-watch-agent")
@app.get("/personal-watch-agent.html")
async def personal_watch_agent_page():
    return _frontend_file("personal-watch-agent.html")


@app.get("/brandshield-agent")
@app.get("/brandshield-agent.html")
async def brandshield_agent_page():
    return _frontend_file("brandshield-agent.html")


@app.get("/lab")
@app.get("/lab.html")
async def lab_page():
    return _frontend_file("lab.html")


@app.get("/favicon.ico")
async def favicon():
    ico = FRONTEND_DIR / "favicon.ico"
    if ico.exists():
        return FileResponse(str(ico))
    return JSONResponse({"status": "no favicon"}, status_code=404)


@app.get("/dashboard.js")
async def dashboard_js():
    return _frontend_file("dashboard.js")


@app.get("/{filename:path}")
async def serve_static_root(filename: str):
    """Serve any static asset located in frontend directory at root URL."""
    if ".." in filename or "\\" in filename or "\x00" in filename:
        raise HTTPException(status_code=400, detail="Invalid path")
    safe_root = os.path.realpath(str(FRONTEND_DIR))
    target_path = os.path.realpath(os.path.join(safe_root, filename))
    try:
        common = os.path.commonpath([safe_root, target_path])
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid path")
    if common != safe_root:
        raise HTTPException(status_code=400, detail="Invalid path")
    if os.path.isfile(target_path):
        return FileResponse(target_path)
    raise HTTPException(status_code=404, detail=f"File not found: {filename}")


if __name__ == "__main__":
    import uvicorn
    bind_host = os.environ.get("AEGIS_HOST", "127.0.0.1")
    bind_port = int(os.environ.get("PORT", "8000"))
    logger.info(f"[FastAPI] Starting server on http://{bind_host}:{bind_port}")
    uvicorn.run(app, host=bind_host, port=bind_port)
