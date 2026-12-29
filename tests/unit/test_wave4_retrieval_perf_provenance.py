"""Wave 4 TDD regressions: Authority tiers, CandidateRanker permutation invariance
& P@1 recovery, FactCheck textRating, RAG/HTML speed + retraction flagging,
4-way stateless specialist concurrency, Indian wire syndication & provenance,
Scout non-hardcoded listing copy, and dead-code cleanup."""

from __future__ import annotations

import asyncio
import json
import random
import threading
import time
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


# ── 1. AEGIS-P1-002: Source Authority Hierarchy ──────────────────────────────

def test_authoritative_science_regulators_and_factcheckers_outrank_random_github_repo():
    from backend.services.research.source_quality import classify_and_score

    github_random = classify_and_score(
        "https://github.com/randomuser/conspiracy-notes/blob/main/README.md",
        title="Random user repo claim",
        content="Unverified user notes about vaccine claims.",
    )
    reddit_post = classify_and_score(
        "https://www.reddit.com/r/news/comments/abc123/rumor/",
        title="Reddit thread",
        content="Community discussion.",
    )
    x_post = classify_and_score(
        "https://x.com/randomacct/status/1234567890",
        title="Tweet",
        content="Social media claim.",
    )

    authoritative_urls = [
        ("https://www.nature.com/articles/s41586-024-07000-1", "Nature peer-reviewed study"),
        ("https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=55555", "RBI Press Release"),
        ("https://www.sebi.gov.in/media/press-releases/2025/pr-123.html", "SEBI Press Release"),
        ("https://www.bseindia.com/xml-data/corpfiling/AttachLive/filing.pdf", "BSE Filing"),
        ("https://www.nseindia.com/companies-listing/corporate-filings-announcements.html", "NSE Filing"),
        ("https://pib.gov.in/PressReleasePage.aspx?PRID=2000001", "PIB Official Release"),
        ("https://www.snopes.com/fact-check/sample-claim/", "Snopes Fact Check"),
        ("https://www.altnews.in/fact-check-sample-claim/", "Alt News Fact Check"),
        ("https://www.boomlive.in/fact-check/sample-claim-12345", "BOOM Live Fact Check"),
    ]

    for url, title in authoritative_urls:
        scored = classify_and_score(url, title=title, content=f"{title} official documentation and findings.")
        assert scored["quality_score"] > github_random["quality_score"], (
            f"{url} ({scored['quality_score']}) must outrank random github.com repo ({github_random['quality_score']})"
        )
        assert scored["quality_score"] > reddit_post["quality_score"]
        assert scored["quality_score"] > x_post["quality_score"]

    assert github_random["primary_source"] is False, "Arbitrary user GitHub repo must not be marked primary_source=True"


# ── 2. AEGIS-P1-003: CandidateRanker Permutation Invariance & Frozen Benchmark ─

def test_candidate_ranker_is_permutation_invariant():
    from backend.services.research.candidate_ranker import candidate_ranker
    from backend.services.research.research_models import EvidenceItem
    from backend.services.research.source_quality import source_quality_engine

    base_items = [
        EvidenceItem(
            id="c1",
            canonical_url="https://reuters.com/tech/irrelevant-gadget",
            title="Smartphone screen trends in Europe",
            snippet="Display manufacturers announced brighter panels.",
            source_name="Reuters",
        ),
        EvidenceItem(
            id="c2",
            canonical_url="https://reuters.com/business/nvidia-blackwell-delay",
            title="Nvidia Blackwell AI chip packaging delay confirmed by suppliers",
            snippet="Nvidia confirmed Blackwell GPU packaging adjustments impacting Q4 shipments.",
            source_name="Reuters",
        ),
        EvidenceItem(
            id="c3",
            canonical_url="https://bloomberg.com/news/nvidia-earnings-note",
            title="Nvidia shares slip on supply chain commentary",
            snippet="Analysts watch Nvidia server demand.",
            source_name="Bloomberg",
        ),
    ]
    for it in base_items:
        source_quality_engine.classify_and_score(it, target_name="Nvidia")

    r_forward = candidate_ranker.rank_candidates(list(base_items), target_name="Nvidia", intent="Nvidia Blackwell packaging delay", domain="financial")
    r_reverse = candidate_ranker.rank_candidates(list(reversed(base_items)), target_name="Nvidia", intent="Nvidia Blackwell packaging delay", domain="financial")

    assert r_forward[0].id == "c2"
    assert r_reverse[0].id == "c2", "CandidateRanker top-1 must not depend on input candidate order!"


def test_candidate_ranker_recovers_frozen_104_scenario_precision():
    from backend.services.research.candidate_ranker import candidate_ranker
    from backend.services.research.research_models import EvidenceItem
    from backend.services.research.source_quality import source_quality_engine

    bench_dir = REPO_ROOT / "tests" / "retrieval_benchmark"
    scenarios = [json.loads(line) for line in (bench_dir / "scenarios.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    candidates = [json.loads(line) for line in (bench_dir / "candidates.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    labels = {row["candidate_id"]: row for row in (json.loads(line) for line in (bench_dir / "labels.jsonl").read_text(encoding="utf-8").splitlines() if line.strip())}

    cands_by_sid = defaultdict(list)
    for c in candidates:
        cands_by_sid[c["scenario_id"]].append(c)

    agent_domain = {"brandshield": "brand", "scout": "financial", "trending": "trending", "personal_watch": "personal"}
    p1_all, ent1_all, p1_holdout, p1_brand = [], [], [], []

    for sc in scenarios:
        sid = sc["scenario_id"]
        ent = sc.get("expected_entity")
        target = ent["canonical"] if isinstance(ent, dict) and ent.get("canonical") else sc.get("target_canonical", "")
        dom = agent_domain.get(sc["agent"], "general")
        items = []
        for c in cands_by_sid[sid]:
            ev = EvidenceItem(
                id=c["candidate_id"],
                canonical_url=c.get("url", ""),
                title=c.get("title", ""),
                snippet=c.get("snippet", ""),
                content=c.get("snippet", ""),
                source_name=c.get("source", ""),
                channel=c.get("channel", "web"),
                published_at=c.get("published_at", "") or "",
            )
            source_quality_engine.classify_and_score(ev, target_name=target)
            items.append(ev)

        ranked = candidate_ranker.rank_candidates(items, target_name=target, intent=sc["query"], domain=dom)
        top_lb = labels[ranked[0].id]
        hit = 1.0 if top_lb["gold_grade"] >= 2 else 0.0
        p1_all.append(hit)
        t_low = target.lower()
        c_ent = top_lb.get("gold_entity", "").lower()
        ent1_all.append(1.0 if (t_low and (t_low in c_ent or c_ent in t_low)) else 0.0)
        if sc.get("split") == "holdout":
            p1_holdout.append(hit)
        if sc.get("agent") == "brandshield":
            p1_brand.append(hit)

    mean = lambda xs: sum(xs) / len(xs)
    assert mean(p1_all) >= 0.52, f"Overall P@1={mean(p1_all):.4f} below 0.52 target"
    assert mean(ent1_all) >= 0.93, f"Ent@1={mean(ent1_all):.4f} below 0.93 target"
    assert mean(p1_holdout) >= 0.40, f"Holdout P@1={mean(p1_holdout):.4f} below 0.40 target"
    assert mean(p1_brand) >= 0.65, f"BrandShield P@1={mean(p1_brand):.4f} below 0.65 target"


# ── 3. AEGIS-P1-015: FactCheckAdapter textRating & Contradiction Query ───────

def test_factcheck_adapter_reads_textRating_and_planner_has_contradiction_query(monkeypatch):
    from backend.infrastructure.acquisition.adapters.factcheck import factcheck_adapter as mod
    from backend.services.agent_reach.planner import RetrievalPlanner

    monkeypatch.setenv("GOOGLE_FACTCHECK_API_KEY", "test-key")
    payload = {
        "claims": [{
            "text": "Sample claim",
            "claimant": "Viral post",
            "claimReview": [{
                "publisher": {"name": "Alt News"},
                "url": "https://www.altnews.in/sample-debunk/",
                "textRating": "False",
                "title": "Fact Check: Sample claim is false",
            }],
        }]
    }
    fake_resp = SimpleNamespace(status_code=200, body=json.dumps(payload).encode("utf-8"))
    monkeypatch.setattr(mod, "fetch_public_http", lambda *a, **k: fake_resp)
    adapter = mod.FactCheckAdapter()
    cands = adapter.discover("Sample claim", limit=1)
    assert len(cands) == 1
    assert cands[0].metadata["textual_rating"] == "False"

    plan = RetrievalPlanner().plan("Boiled lemon water cures diabetes", domain="fact_check")
    all_q_texts = " ".join(
        q["query_text"].lower()
        for q_list in plan.multi_channel_queries.values()
        for q in q_list
    ) + " " + " ".join(v.lower() for v in plan.domain_queries.values())
    assert any(tok in all_q_texts for tok in ("debunk", "false", "fact check", "contradict", "refut"))


# ── 4. AEGIS-P1-004/006 & P3-003: Fast Extraction, Retraction Flag & ORJSON ──

def test_page_extraction_uses_lxml_and_flags_retractions():
    from bs4 import BeautifulSoup
    from backend.infrastructure.acquisition.adapters.web import page_extraction

    assert page_extraction._BS_PARSER == "lxml"
    html = """<html><head><title>Notice</title></head><body><article>
      <p>RETRACTED: The earlier statement claiming 200% growth has been formally withdrawn by the editors.</p>
      <p>Readers should rely on the revised audited filing released today.</p>
    </article></body></html>"""
    soup = BeautifulSoup(html, page_extraction._BS_PARSER)
    details = page_extraction.extract_observed_page_details(soup, "https://example.org/article")
    assert details.get("has_correction_or_retraction") is True
    assert len(details["potential_corrections"]) >= 1


def test_app_uses_orjson_response_when_installed():
    from fastapi.responses import ORJSONResponse
    from backend.main import app

    assert issubclass(app.router.default_response_class, ORJSONResponse)


# ── 5. AEGIS-P1-001: 4-Way Stateless Specialist Concurrency ──────────────────

def test_four_concurrent_specialist_scans_succeed_without_429_and_fifth_rejects(monkeypatch):
    from fastapi import HTTPException
    from backend.api import agents

    barrier = threading.Barrier(4, timeout=3.0)
    hold = threading.Event()
    active_ids = []

    def fake_scan(**kwargs):
        active_ids.append(threading.get_ident())
        barrier.wait()
        hold.wait(timeout=3.0)
        return {"status": "success", "sources": []}

    monkeypatch.setattr(agents, "create_brandshield_agent", lambda: SimpleNamespace(scan=fake_scan))

    async def run():
        payload = agents.BrandShieldScanRequest(brand_name="ExampleBrand")
        tasks = [asyncio.create_task(agents.brandshield_scan(payload)) for _ in range(4)]
        try:
            # Wait until all 4 workers are inside fake_scan concurrently
            deadline = time.monotonic() + 2.5
            while len(active_ids) < 4 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            assert len(active_ids) == 4, f"Expected 4 concurrent scans, got {len(active_ids)}"
            # 5th concurrent scan must cleanly reject with 429
            with pytest.raises(HTTPException) as err:
                await agents.brandshield_scan(payload)
            assert err.value.status_code == 429
            assert err.value.headers["Retry-After"] == "3"
        finally:
            hold.set()
            results = await asyncio.gather(*tasks)
        assert len(results) == 4 and all(r["status"] == "success" for r in results)

    asyncio.run(run())


# ── 6. AEGIS-P1-013: Indian Wire Clustering, Replay Offsets & Clean Dossiers ─

def test_indian_wire_syndication_clusters_pti_ani_ians_into_single_origin():
    from backend.services.research.source_independence import source_independence_engine
    from backend.services.research.research_models import EvidenceItem

    items = [
        EvidenceItem(id="ev1", canonical_url="https://www.ptinews.com/story/123", title="RBI keeps repo rate unchanged at 6.5%", snippet="New Delhi (PTI): RBI Governor announced..."),
        EvidenceItem(id="ev2", canonical_url="https://www.thehindu.com/business/rbi-repo-rate", title="RBI keeps repo rate unchanged at 6.5%", snippet="New Delhi, PTI: Reserve Bank of India held rates steady..."),
        EvidenceItem(id="ev3", canonical_url="https://economictimes.indiatimes.com/news/rbi-rate", title="Central bank holds policy rate steady", snippet="Reporting via Press Trust of India (PTI) dispatch."),
    ]
    _, clusters = source_independence_engine.cluster_independence(items)
    assert len(clusters) == 1, f"All 3 PTI syndicated items must collapse into 1 origin cluster, got {clusters}"


def test_replay_ledger_persists_offsets_full_hashes_and_non_negative_latency(tmp_path):
    from backend.services.research.replay_ledger import ReplayLedger
    from backend.services.research.research_models import EvidenceItem

    ledger = ReplayLedger(str(tmp_path))
    item = EvidenceItem(
        id="ev_off_1",
        canonical_url="https://reuters.com/world/story",
        title="Reuters Story",
        snippet="Official announcement confirmed by central bank.",
        content="Prefix text. Official announcement confirmed by central bank. Suffix.",
        relevant_excerpt="Official announcement confirmed by central bank.",
        excerpt_start=13,
        excerpt_end=61,
    )
    sid = ledger.record_investigation(
        target="Central bank announcement",
        domain="fact_check",
        summary="Confirmed",
        candidates=[item],
        findings=[],
        queries=[{"channel": "news", "query_text": "central bank"}],
        telemetry={"total_latency_ms": -5},
        lineage_graph={"nodes": [], "edges": [], "metrics": {}},
    )
    dossier = ledger.get_dossier(sid)
    assert dossier["latency_ms"] >= 0
    snap = dossier["candidate_snapshots"]["ev_off_1"]
    assert len(snap["sha256"]) == 64
    assert snap.get("excerpt_start") == 13
    assert snap.get("excerpt_end") == 61


def test_local_dossiers_directory_has_zero_corrupt_top_level_json():
    dossiers_dir = REPO_ROOT / "backend" / "data" / "dossiers"
    if not dossiers_dir.exists():
        pytest.skip("No local dossiers directory present")
    bad = []
    for path in dossiers_dir.glob("*.json"):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            bad.append(path.name)
    assert bad == [], f"Found {len(bad)} corrupt top-level dossier JSONs: {bad[:5]}"


# ── 7. AEGIS-P2-002 & P2-004: Scout Generic Copy & Dead Code Removal ─────────

def test_scout_ambiguous_listing_does_not_hardcode_lenovo():
    scout_src = (REPO_ROOT / "backend" / "agents" / "scout" / "agent.py").read_text(encoding="utf-8")
    assert "multiple Lenovo markets/currencies" not in scout_src


def test_dead_synthetic_coordinator_and_unused_db_models_removed():
    assert not (REPO_ROOT / "backend" / "agents" / "coordinator_agent.py").exists()
    assert not (REPO_ROOT / "backend" / "db" / "models.py").exists()
