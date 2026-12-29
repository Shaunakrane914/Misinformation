"""
Aegis Protocol — Specialized Agents & War Room API Router
=========================================================
Endpoints for:
- Scout Agent (Financial Threat Intelligence & Stock Telemetry)
- BrandShield Agent (Counterfeits, Fake Reviews & Brand Defamation)
- Personal Watch Agent (VIP Reputation, Deepfakes & Impersonation)
- Trending Agent (Narrative Velocity, RSS Streams & Crisis PR)
- War Room (Live Threat Signals & Incident Response Countermeasures)
"""

import asyncio
import json
import logging
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import quote as quote_url
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.db import database as db
from backend.agents.trending_agent import TrendingAgent
from backend.services.report_builder import ReportBuilder
from backend.api.security import require_response_operator
from backend.infrastructure.acquisition.network.http import fetch_public_http
from backend.application.research.progress import report_progress
from backend.api.research_stream import EventStreamResponse

logger = logging.getLogger(__name__)


def _sync_investigation_status(payload, report):
    """Publish transport failure explicitly without mutating builder inputs."""
    if isinstance(payload, dict) and report.investigation_status:
        payload["investigation_status"] = report.investigation_status
        if report.investigation_status == "ACQUISITION_FAILED":
            payload["status"] = "ACQUISITION_FAILED"

router = APIRouter()

class _BoundedScanAdmission:
    """Lock-compatible bounded concurrency admission controller (default 4 concurrent stateless scans)."""

    def __init__(self, capacity: int = 4) -> None:
        self.capacity = max(1, int(capacity))
        self._sem = threading.BoundedSemaphore(self.capacity)
        self._mu = threading.Lock()
        self._active = 0

    def acquire(self, blocking: bool = False) -> bool:
        acquired = self._sem.acquire(blocking=blocking)
        if acquired:
            with self._mu:
                self._active += 1
        return acquired

    def release(self) -> None:
        with self._mu:
            if self._active <= 0:
                raise RuntimeError("release unlocked admission controller")
            self._active -= 1
        self._sem.release()

    def locked(self) -> bool:
        with self._mu:
            return self._active >= self.capacity


_MAX_AGENT_CONCURRENCY = max(1, int(os.getenv("AEGIS_AGENT_MAX_CONCURRENCY", "4")))

# Lazy-loaded agent getters (retained for compatibility) + stateless per-request factories
_scout_agent = None
_trending_agent = None
_brandshield_agent = None
_personal_agent = None
_scan_locks = {
    name: _BoundedScanAdmission(_MAX_AGENT_CONCURRENCY)
    for name in ("scout", "trending", "brandshield", "personal")
}


def create_scout_agent():
    from backend.agents.scout_agent import ScoutAgent
    return ScoutAgent()


def create_trending_agent():
    return TrendingAgent()


def create_brandshield_agent():
    from backend.agents.brandshield_agent import BrandShieldAgent
    return BrandShieldAgent()


def create_personal_agent():
    from backend.agents.personal_agent import PersonalWatchAgent
    return PersonalWatchAgent()


def _run_bounded_scan(name, callback, research_profile=None):
    """Bound concurrent specialist scans without blocking the asyncio event loop.

    Each scan instantiates an isolated agent instance so concurrent scans up to
    the configured semaphore capacity cannot share mutable session state.
    Requests exceeding capacity are rejected with 429 rather than queued unboundedly.
    """
    lock = _scan_locks[name]
    if not lock.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Agent is handling another scan; retry shortly", headers={"Retry-After": "3"})
    try:
        from backend.application.research.progress import requested_research_profile
        profile_token = requested_research_profile.set(research_profile)
        report_progress(phase="analysis", completed=1, total=3)
        try:
            from backend.infrastructure.llm.advisory_policy import investigation_scope
            # Several research passes inside one API scan share ONE advisory
            # allowance; nested pipeline scopes must not reopen the budget.
            with investigation_scope():
                result = callback()
        finally:
            requested_research_profile.reset(profile_token)
        report_progress(phase="report", completed=2, total=3)
        return result
    finally:
        lock.release()


def _default_get_scout_agent():
    global _scout_agent
    if _scout_agent is None:
        _scout_agent = create_scout_agent()
    return _scout_agent


def _default_get_trending_agent():
    global _trending_agent
    if _trending_agent is None:
        _trending_agent = create_trending_agent()
    return _trending_agent


def _default_get_brandshield_agent():
    global _brandshield_agent
    if _brandshield_agent is None:
        _brandshield_agent = create_brandshield_agent()
    return _brandshield_agent


def _default_get_personal_agent():
    global _personal_agent
    if _personal_agent is None:
        _personal_agent = create_personal_agent()
    return _personal_agent


get_scout_agent = _default_get_scout_agent
get_trending_agent = _default_get_trending_agent
get_brandshield_agent = _default_get_brandshield_agent
get_personal_agent = _default_get_personal_agent


# ── Request Models ───────────────────────────────────────────────────────────

class ScoutAnalyzeRequest(BaseModel):
    research_profile: Optional[Literal["QUICK", "STANDARD", "DEEP"]] = None
    ticker: str = Field(..., min_length=1, max_length=80, description="Stock ticker symbol (e.g. 'NVDA', 'TATAMOTORS.NS')", json_schema_extra={"example": "NVDA"})
    query: Optional[str] = Field(None, max_length=2000, description="Optional search query override.", json_schema_extra={"example": "Nvidia Blackwell AI chip delay packaging defect"})


class BrandShieldScanRequest(BaseModel):
    research_profile: Optional[Literal["QUICK", "STANDARD", "DEEP"]] = None
    brand_name: str = Field(..., min_length=1, max_length=200, description="Brand, company, or trademark name.", json_schema_extra={"example": "Sony Electronics"})
    query: Optional[str] = Field(None, max_length=2000, description="Optional search query override or specific product line.", json_schema_extra={"example": "Nike Air Max counterfeit fake store"})


class PersonalScanRequest(BaseModel):
    research_profile: Optional[Literal["QUICK", "STANDARD", "DEEP"]] = None
    name: str = Field(..., min_length=1, max_length=200, description="Full name of VIP, executive, creator, or public figure.", json_schema_extra={"example": "Sam Altman"})
    official_handles: Optional[Dict[str, str]] = Field(None, description="Legacy field name: user-supplied candidate handles, not authenticated official identities.", json_schema_extra={"example": {"twitter": "@sama"}})
    phone_number: Optional[str] = Field(None, description="Optional phone number for Twilio security alerts.")
    aliases: Optional[List[str]] = Field(None, description="Known public aliases, nicknames, or common spellings.", json_schema_extra={"example": ["Sama"]})
    category: Optional[str] = Field(None, description="'executive' | 'creator' | 'public_figure' | 'researcher' | 'employee'", json_schema_extra={"example": "executive"})
    official_domains: Optional[List[str]] = Field(None, description="Legacy field name: user-supplied candidate domains, not authenticated official domains.")
    monitoring_terms: Optional[List[str]] = Field(None, description="Specific terms, project names, or controversy keywords to monitor.")
    alert_preferences: Optional[Dict[str, Any]] = Field(None, description="Alert settings: level ('HIGH_ONLY', 'HIGH_AND_MEDIUM', 'ALL_NEW_THREATS').")
    query: Optional[str] = Field(None, description="Optional custom query override.")


class TrendingScanRequest(BaseModel):
    research_profile: Optional[Literal["QUICK", "STANDARD", "DEEP"]] = None
    asset_name: Optional[str] = Field(None, description="Company, asset, or entity name.", json_schema_extra={"example": "Deepika Padukone"})
    query: Optional[str] = Field(None, description="Search query or discovery question.", json_schema_extra={"example": "What's trending in India?"})
    identifiers: Optional[Any] = Field(None, description="Keywords, cashtags, or dict of URLs/hashtags.")
    category: Optional[str] = Field(None, description="'entertainment' | 'technology' | 'business' | 'cinema' | 'general'")
    mode: Optional[str] = Field(None, description="'entity' | 'discovery' | 'auto'")


class DefenseRequest(BaseModel):
    rumor_text: str = Field(..., min_length=1, max_length=5000, description="Misinformation or smear claim text.", json_schema_extra={"example": "Secret leaked audit confirms company is declaring bankruptcy next week."})


class DeployResponseRequest(BaseModel):
    event_id: int = Field(..., gt=0, description="ID of verified threat event.")
    response_type: Literal["cease_desist", "official_denial", "ceo_alert", "sec_filing"] = Field(..., description="Operator response measure.", json_schema_extra={"example": "official_denial"})


STOCK_NAME_MAP = {
    'NVIDIA': 'NVDA', 'APPLE': 'AAPL', 'TESLA': 'TSLA', 'MICROSOFT': 'MSFT',
    'GOOGLE': 'GOOGL', 'ALPHABET': 'GOOGL', 'AMAZON': 'AMZN', 'META': 'META',
    'FACEBOOK': 'META', 'NETFLIX': 'NFLX', 'TATA MOTORS': 'TATAMOTORS.NS',
    'TATAMOTORS': 'TATAMOTORS.NS', 'RELIANCE': 'RELIANCE.NS', 'INFOSYS': 'INFY.NS',
    'TCS': 'TCS.NS', 'HDFC': 'HDFCBANK.NS', 'HDFCBANK': 'HDFCBANK.NS',
    'WIPRO': 'WIPRO.NS', 'ICICI': 'ICICIBANK.NS', 'SBI': 'SBIN.NS', 'ADANI': 'ADANIENT.NS',
}


# ── Stock Telemetry & Scout Agent ────────────────────────────────────────────

@router.get("/api/stock", tags=["Scout Agent (Financial Intelligence)"], summary="Real-Time Stock Price & Volatility Z-Score")
@router.get("/.netlify/functions/stock", tags=["Scout Agent (Financial Intelligence)"])
def get_stock_quote(ticker: str = Query("NVDA", min_length=1, max_length=80)):
    """Fetch live stock price and volatility metrics server-side."""
    clean_sym = ticker.strip().upper()
    sym = STOCK_NAME_MAP.get(clean_sym, clean_sym)
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote_url(sym, safe='')}?interval=1d&range=5d"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"}
        response = fetch_public_http(url, headers=headers, timeout=5.0, max_bytes=1_000_000, max_attempts=1)
        if response.status_code == 200:
            data = json.loads(response.body)
            result = data.get("chart", {}).get("result", [])
            if result:
                meta = result[0].get("meta", {})
                quote = result[0].get("indicators", {}).get("quote", [{}])[0]
                closes = [p for p in quote.get("close", []) if p is not None]
                curr = meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0)
                prev = meta.get("chartPreviousClose") or (closes[-2] if len(closes) >= 2 else curr)
                drop = (((curr - prev) / prev) * 100) if prev and prev > 0 else 0.0
                z_score = 0.0
                if len(closes) >= 3:
                    avg = sum(closes) / len(closes)
                    variance = sum((x - avg) ** 2 for x in closes) / len(closes)
                    std_dev = variance ** 0.5
                    if std_dev > 0:
                        z_score = (curr - avg) / std_dev
                is_crashing = (drop <= -3.0) or (z_score <= -2.0)
                return {
                    "ticker": meta.get("symbol", sym),
                    "name": meta.get("longName") or meta.get("shortName") or sym,
                    "current_price": round(float(curr), 2),
                    "prev_close": round(float(prev), 2),
                    "drop_percent": round(float(drop), 2),
                    "z_score": round(float(z_score), 2),
                    "currency": meta.get("currency") or ("INR" if sym.endswith(".NS") or sym.endswith(".BO") else "USD"),
                    "is_crashing": is_crashing
                }
    except Exception as e:
        logger.warning(f"[Stock] Quote fetch failed for {sym}: {e}")

    is_inr = sym.endswith(".NS") or sym.endswith(".BO")
    return {
        "ticker": sym,
        "name": sym,
        "current_price": 0.0,
        "prev_close": 0.0,
        "drop_percent": 0.0,
        "z_score": 0.0,
        "currency": "INR" if is_inr else "USD",
        "is_crashing": False,
        "status": "Telemetry Standby"
    }


@router.post("/api/scout/analyze", tags=["Scout Agent (Financial Intelligence)"], summary="Stock Volatility & Coordinated Short Attack Analysis")
@router.post("/scout/analyze", tags=["Scout Agent (Financial Intelligence)"])
async def analyze_stock_live(request: ScoutAnalyzeRequest):
    """
    Financial Intelligence Research Terminal analysis:
    Orchestrates market telemetry, Agent Reach multi-channel retrieval (News, Reddit, Twitter,
    YouTube, RSS), primary source escalation, evidence deduplication, catalyst reasoning,
    narrative clustering, contradiction analysis, research timeline, and short attack risk.
    """
    logger.info(f"[API] POST /api/scout/analyze - ticker={request.ticker}")
    try:
        def analyze():
            agent = create_scout_agent() if get_scout_agent is _default_get_scout_agent else get_scout_agent()
            return agent.analyze_stock(ticker=request.ticker, query=request.query)
        result = await asyncio.to_thread(_run_bounded_scan, "scout", analyze, request.research_profile)

        # If stock price is 0, attempt live quote fallback
        if not result.get("stock", {}).get("current_price") and "entity_resolution" not in result:
            quote_data = await asyncio.to_thread(get_stock_quote, request.ticker)
            if quote_data and quote_data.get("current_price", 0) > 0:
                result["stock"] = quote_data

        # ── Unified Report (schema v3.8.0) ────────────────────────────────────
        try:
            _unified = ReportBuilder.from_scout_result(
                query=request.query or request.ticker,
                scout_data=result,
            )
            _ur_dict = _unified.to_dict()
            if result.get("social_signals"):
                _ur_dict["social_signals"] = result["social_signals"]
            if result.get("scrape_showcase"):
                _ur_dict["scrape_showcase"] = result["scrape_showcase"]
            result["unified_report"] = _ur_dict
            _sync_investigation_status(result, _unified)
        except Exception as _ur_err:
            logger.warning(f"[Scout] unified_report assembly note: {_ur_err}")
            result["unified_report"] = None

        from backend.services.investigation_history import record_result
        return await record_result(result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Error in scout analysis: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Scout analysis failed")


# ── Trending Agent ───────────────────────────────────────────────────────────

@router.post("/api/trending/scan", tags=["Trending & Contagion Agent"], summary="Viral Narrative Velocity & Critical Alerts")
async def trending_scan(request: TrendingScanRequest):
    """Trigger the Trending Agent ingestion pass for an asset/celebrity."""
    target_name = request.asset_name or request.query or "General"
    logger.info(f"[API] POST /api/trending/scan - asset={target_name} mode={request.mode}")
    try:
        ident_dict = dict(request.identifiers) if isinstance(request.identifiers, dict) else {}
        if request.query:
            ident_dict["claim_text"] = request.query
        def scan():
            agent = create_trending_agent() if get_trending_agent is _default_get_trending_agent else get_trending_agent()
            return agent.scan(
                target_name, identifiers=ident_dict, category=request.category, mode=request.mode
            )
        result = await asyncio.to_thread(_run_bounded_scan, "trending", scan, request.research_profile)
        try:
            from backend.services.alerts import check_critical_threats
            result["alerts"] = await asyncio.to_thread(check_critical_threats, result)
        except Exception as alert_err:
            logger.warning(f"Alert check note: {alert_err}")
            result["alerts"] = []

        # ── Unified Report (schema v3.8.0) ────────────────────────────────────
        try:
            _unified = ReportBuilder.from_trending_result(
                query=request.query or target_name,
                trend_data=result,
            )
            _ur_dict = _unified.to_dict()
            if result.get("social_signals"):
                _ur_dict["social_signals"] = result["social_signals"]
            if result.get("scrape_showcase"):
                _ur_dict["scrape_showcase"] = result["scrape_showcase"]
            result["unified_report"] = _ur_dict
            _sync_investigation_status(result, _unified)
        except Exception as _ur_err:
            logger.warning(f"[Trending] unified_report assembly note: {_ur_err}")
            result["unified_report"] = None

        from backend.services.investigation_history import record_result
        return await record_result(result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Trending scan failed: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Trending scan failed")


@router.post("/api/defense/generate", tags=["Trending & Contagion Agent"], summary="Generate Rapid Crisis PR Defense Statement")
def generate_defense_endpoint(request: DefenseRequest, _operator: None = Depends(require_response_operator)):
    """Operator-gated PR defense statement generator using Gemini."""
    logger.info("[API] POST /api/defense/generate")
    try:
        from backend.services.intelligence import generate_defense
        statement = generate_defense(request.rumor_text)
        return {"defense_statement": statement}
    except Exception as e:
        logger.error(f"[API] Defense generation failed: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Defense generation failed")


@router.get("/api/trending-news", tags=["Trending & Contagion Agent"], summary="Real-Time Market Moving Google News Feeds")
def get_trending_news():
    """Fetch live trending stock market news from Google News RSS."""
    logger.info("[API] GET /api/trending-news")
    try:
        trending = TrendingAgent()
        search_queries = [
            "Indian stock market", "Reliance Industries", "Tata Motors", "Infosys",
            "US stock market", "Apple", "Tesla", "Microsoft"
        ]
        all_articles = []
        for query in search_queries:
            articles = trending.fetch_targeted_news(query, window_mins=1440)
            all_articles.extend(articles)

        unique_articles = {a['title']: a for a in all_articles}.values()
        sorted_articles = sorted(unique_articles, key=lambda x: x.get('published', ''), reverse=True)[:4]

        news_items = [{
            'title': a.get('title', 'No title'),
            'link': a.get('link', '#'),
            'time': a.get('age_minutes', 0),
            'source': 'Market News'
        } for a in sorted_articles]

        return {"items": news_items, "count": len(news_items)}
    except Exception as e:
        logger.error(f"[API] Error fetching trending news: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Failed to fetch trending news")


# ── Personal Watch Agent ─────────────────────────────────────────────────────

@router.post("/api/personal/scan", tags=["Personal Watch Agent (VIP Protection)"], summary="Personal Identity & Online Threat Intelligence Scan")
@router.post("/api/personal-watch/scan", tags=["Personal Watch Agent (VIP Protection)"])
async def personal_watch_scan(request: PersonalScanRequest):
    """
    Run Personal Watch 2.0: Personal Identity & Online Threat Intelligence Scan.
    Discovers and investigates impersonation, scams, phishing, deepfakes, smear campaigns,
    and narrative spread across public web and social channels with verified evidence provenance.
    """
    logger.info(f"[API] POST /api/personal/scan - Subject: {request.name}")
    try:
        from backend.agents.personal_agent import process_personal_watch
        vip_profile = {
            "name": request.name,
            "official_handles": request.official_handles or {},
            "phone_number": request.phone_number,
            "aliases": request.aliases or [],
            "category": request.category or "public_figure",
            "official_domains": request.official_domains or [],
            "monitoring_terms": request.monitoring_terms or [],
            "alert_preferences": request.alert_preferences or {"level": "HIGH_ONLY"},
            "query": request.query
        }
        results = await asyncio.to_thread(
            _run_bounded_scan, "personal", lambda: process_personal_watch(vip_profile), request.research_profile
        )

        # ── Unified Report (schema v3.8.0) ────────────────────────────────────
        try:
            _unified = ReportBuilder.from_personal_result(
                query=request.query or request.name,
                personal_data=results if isinstance(results, dict) else {},
            )
            if isinstance(results, dict):
                _ur_dict = _unified.to_dict()
                if results.get("social_signals"):
                    _ur_dict["social_signals"] = results["social_signals"]
                if results.get("scrape_showcase"):
                    _ur_dict["scrape_showcase"] = results["scrape_showcase"]
                results["unified_report"] = _ur_dict
                _sync_investigation_status(results, _unified)
        except Exception as _ur_err:
            logger.warning(f"[PersonalWatch] unified_report assembly note: {_ur_err}")

        from backend.services.investigation_history import record_result
        return await record_result(results)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Personal Watch scan failed: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Personal Watch scan failed")


# ── BrandShield Agent ────────────────────────────────────────────────────────
 
@router.post("/api/brandshield/scan", tags=["BrandShield Agent (Brand Defense)"], summary="Counterfeit, Fake Review & Brand Defamation Scan")
@router.post("/brandshield/scan", tags=["BrandShield Agent (Brand Defense)"])
async def brandshield_scan(request: BrandShieldScanRequest):
    """
    Run BrandShield 2.0 brand protection and online threat intelligence scan.
    Investigates online footprint, counterfeits, impersonations, review manipulation,
    and smear campaigns with evidence provenance and clickable source links.
    """
    logger.info(f"[API] POST /api/brandshield/scan - brand={request.brand_name}")
    try:
        def scan():
            agent = create_brandshield_agent() if get_brandshield_agent is _default_get_brandshield_agent else get_brandshield_agent()
            return agent.scan(brand_name=request.brand_name, query=request.query)
        results = await asyncio.to_thread(_run_bounded_scan, "brandshield", scan, request.research_profile)

        # ── Unified Report (schema v3.8.0) ────────────────────────────────────
        try:
            _unified = ReportBuilder.from_brandshield_result(
                query=request.query or request.brand_name,
                brand_data=results if isinstance(results, dict) else {},
            )
            if isinstance(results, dict):
                _ur_dict = _unified.to_dict()
                if results.get("social_signals"):
                    _ur_dict["social_signals"] = results["social_signals"]
                if results.get("scrape_showcase"):
                    _ur_dict["scrape_showcase"] = results["scrape_showcase"]
                results["unified_report"] = _ur_dict
                _sync_investigation_status(results, _unified)
        except Exception as _ur_err:
            logger.warning(f"[BrandShield] unified_report assembly note: {_ur_err}")

        from backend.services.investigation_history import record_result
        return await record_result(results)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] BrandShield scan failed: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="BrandShield scan failed")


# ── War Room & Incident Response ─────────────────────────────────────────────

@router.post("/api/scout/analyze/stream", tags=["Scout Agent (Financial Intelligence)"], response_class=EventStreamResponse)
async def scout_analysis_stream(request: ScoutAnalyzeRequest):
    from backend.api.research_stream import analysis_stream
    return analysis_stream("scout", lambda: analyze_stock_live(request), _scan_locks["scout"])


@router.post("/api/trending/scan/stream", tags=["Trending & Contagion Agent"], response_class=EventStreamResponse)
async def trending_analysis_stream(request: TrendingScanRequest):
    from backend.api.research_stream import analysis_stream
    return analysis_stream("trending", lambda: trending_scan(request), _scan_locks["trending"])


@router.post("/api/brandshield/scan/stream", tags=["BrandShield Agent (Brand Defense)"], response_class=EventStreamResponse)
async def brandshield_analysis_stream(request: BrandShieldScanRequest):
    from backend.api.research_stream import analysis_stream
    return analysis_stream("brandshield", lambda: brandshield_scan(request), _scan_locks["brandshield"])


@router.post("/api/personal/scan/stream", tags=["Personal Watch Agent (VIP Protection)"], response_class=EventStreamResponse)
async def personal_analysis_stream(request: PersonalScanRequest):
    from backend.api.research_stream import analysis_stream
    return analysis_stream("personal", lambda: personal_watch_scan(request), _scan_locks["personal"])


@router.get("/api/war-room/signals", tags=["War Room & Incident Response"], summary="Get Live Detected Market Threat Signals")
@router.get("/war-room/signals", tags=["War Room & Incident Response"])
def get_war_room_signals(limit: int = Query(20, ge=1, le=100)):
    """Get recent active signals detected by the Scout Agent."""
    try:
        if db.supabase:
            response = db.supabase.table("active_signals") \
                .select("*").order("timestamp", desc=True).limit(limit).execute()
            signals = response.data if response.data else []
            return {"signals": signals, "count": len(signals)}
        return {"signals": [], "count": 0}
    except Exception as e:
        logger.warning(f"[API] Signal table fetch note: {str(e)}")
        return {"signals": [], "count": 0, "status": "standby"}


@router.get("/api/feed/live", tags=["War Room & Incident Response"], summary="Get Verified Crisis Threats Feed")
@router.get("/feed/live", tags=["War Room & Incident Response"])
def get_live_feed(limit: int = Query(10, ge=1, le=100)):
    """Get recent verified threats (correlated misinformation + stock crashes)."""
    try:
        if db.supabase:
            response = db.supabase.table("verified_threats") \
                .select("*").order("created_at", desc=True).limit(limit).execute()
            threats = response.data if response.data else []
            return {"threats": threats, "count": len(threats)}
        return {"threats": [], "count": 0}
    except Exception as e:
        logger.warning(f"[API] Verified threats table note: {str(e)}")
        return {"threats": [], "count": 0, "status": "standby"}


@router.post("/api/deploy-response", tags=["War Room & Incident Response"], summary="Deploy Crisis Countermeasure")
@router.post("/deploy-response", tags=["War Room & Incident Response"])
def deploy_response(request: DeployResponseRequest, _operator: None = Depends(require_response_operator)):
    """Deploy a crisis response measure for a verified threat."""
    logger.info(f"[API] POST /deploy-response - event_id={request.event_id}, type={request.response_type}")
    try:
        if not db.supabase:
            raise HTTPException(status_code=503, detail="Database not configured")

        event_response = db.supabase.table("verified_threats").select("*").eq("id", request.event_id).execute()
        if not event_response.data:
            raise HTTPException(status_code=404, detail=f"Event {request.event_id} not found")

        event = event_response.data[0]
        ticker = event.get("ticker")

        scout = get_scout_agent()
        stock_data = scout.check_stock_impact(ticker)
        current_price = stock_data.get("current_price", 0.0)

        measure_payload = {
            "event_id": request.event_id,
            "measure_type": request.response_type,
            "current_stock_price": current_price,
            "stock_price_at_deployment": event.get("current_price"),
            "metadata": {"ticker": ticker, "deployed_via": "api"}
        }
        insert_response = db.supabase.table("deployed_measures").insert(measure_payload).execute()
        db.supabase.table("verified_threats").update({"response_deployed": True}).eq("id", request.event_id).execute()

        return {
            "status": "success",
            "event_id": request.event_id,
            "response_type": request.response_type,
            "current_stock_price": current_price,
            "measure_id": insert_response.data[0]["id"] if insert_response.data else None
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[API] Error deploying response: {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail="Error deploying response")
