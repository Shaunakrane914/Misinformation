"""Regression coverage for the live specialist request shapes."""
from backend.services.agent_reach.source_planner import (
    SourcePlanningEngine, PUBLISHER_FEEDS, ISSUER_DOCUMENT_INDEXES,
)


def _reads(monkeypatch, text, target, intent="general", agent="trending"):
    planner = SourcePlanningEngine()
    monkeypatch.setattr(planner, "_is_executable", lambda *args: True)
    actions = planner._deterministic_actions(text, target, intent, agent, {"web", "rss", "news"})
    return {a.query for a in actions if a.operation == "read"}


def test_time_filter_preserves_announcement_route(monkeypatch):
    for name in ("OpenAI", "Microsoft"):
        assert PUBLISHER_FEEDS[name.lower()] in _reads(monkeypatch, name + " past 7 days", name)
    assert PUBLISHER_FEEDS["openai"] not in _reads(monkeypatch, "Different entity past 7 days", "OpenAI")


def test_regional_feed_is_a_lead(monkeypatch):
    urls = _reads(monkeypatch, "What's trending in India? past 7 days", "India")
    assert PUBLISHER_FEEDS["indianexpress"] in urls
    assert PUBLISHER_FEEDS["thehindu"] in urls


def test_verified_issuer_alias_resolves_index(monkeypatch):
    for target in ("Apple Inc. (AAPL)", "AAPL"):
        assert ISSUER_DOCUMENT_INDEXES["apple"] in _reads(
            monkeypatch, "latest earnings and filings", target, "financial_integrity", "scout")
    assert ISSUER_DOCUMENT_INDEXES["apple"] not in _reads(
        monkeypatch, "latest earnings and filings", "Appleton", "financial_integrity", "scout")


def test_topic_search_preserves_primary_and_independent_discovery(monkeypatch):
    urls = _reads(monkeypatch, "OpenAI past 7 days", "OpenAI")
    assert {"https://openai.com/news/rss.xml", "https://the-decoder.com/tag/openai/feed/"} <= urls
    assert "https://the-decoder.com/tag/openai/feed/" not in _reads(
        monkeypatch, "Unrelated topic past 7 days", "OpenAI")


def test_sitemap_follows_only_observed_issuer_disclosures():
    from backend.application.research.acquisition import _observed_issuer_documents
    from backend.services.research.research_models import EvidenceItem
    from backend.services.research.source_quality import SourceQualityEngine
    release = "https://www.apple.com/newsroom/2025/01/quarter-results/"
    parent = EvidenceItem(id="index", query_class="issuer_documents",
        canonical_url=ISSUER_DOCUMENT_INDEXES["apple"],
        metadata={"read_success": True, "page_metadata": {"content_scope": "SITEMAP_INDEX",
            "observed_links": [{"url": release}, {"url": release.replace("apple.com", "apple.com.invalid")},
                               {"url": "https://www.apple.com/newsroom/sports/"}]}})
    children = _observed_issuer_documents(parent)
    assert [x.canonical_url for x in children] == [release]
    assert not children[0].content and not children[0].primary_source
    quality = SourceQualityEngine()
    for name in ("AAPL", "Apple Inc. (AAPL)"):
        assert quality.classify_and_score(EvidenceItem(id="doc", canonical_url=release), name).primary_source
    assert not quality.classify_and_score(EvidenceItem(id="doc", canonical_url=release), "Appleton").primary_source
    assert not SourceQualityEngine({}).classify_and_score(EvidenceItem(id="doc", canonical_url=release), "AAPL").primary_source


def test_product_search_angles_and_complaint_context(monkeypatch):
    from backend.services.research.passage_records import classify_passage
    planner = SourcePlanningEngine()
    monkeypatch.setattr(planner, "_is_executable", lambda *args: True)
    actions = planner._deterministic_actions("Example Phone X12", "Example Phone X12", "general", "brandshield", {"news", "web"})
    queries = [a.query for a in actions if a.channel == "news"][:3]
    assert '"Example Phone X12" defect' in queries
    assert '"Example Phone X12" consumer complaints' in queries
    assert classify_passage("Some owners of the Example Phone X12 have reported problems with their display after updating.", domain="brand") == "CUSTOMER_COMPLAINT"
    for text in ("Example Phone X12 customers reported no problems after a month of use.",
                 "The Example Phone X12 has a display and an overheating protection feature."):
        assert classify_passage(text, domain="brand") != "CUSTOMER_COMPLAINT"


def test_planned_topic_routes_reach_the_reader_under_default_policy():
    from backend.services.research.planned_source_reads import planned_source_reads
    from backend.services.research.source_registry import source_registry
    plan = SourcePlanningEngine().plan("OpenAI past 7 days", entity="OpenAI",
        domain="trending", agent="trending", use_llm=False)
    seeds = planned_source_reads(plan)
    assert len(seeds) == 2
    for seed in seeds:
        assert source_registry.body_decision(seed.canonical_url)["eligible"]
        assert not seed.content and not seed.primary_source


def test_recent_archive_links_get_read_first_without_inventing_dates():
    from collections import Counter
    from backend.services.research.harvesting import _read_priority
    from backend.services.research.research_models import EvidenceItem
    older, newer = [EvidenceItem(id=key, canonical_url=f"https://example.org/releases/{part}/quarter-results/",
        query_class="observed_issuer_document") for key, part in [("a", "2025/11"), ("z", "2026/01")]]
    def priority(item):
        return _read_priority(item, "Example", "financial", Counter(), Counter())
    assert priority(newer) < priority(older)
    assert not newer.published_at and not older.published_at


def test_scout_orders_returned_financial_passages_by_observed_publication():
    from types import SimpleNamespace as Obj
    from backend.services.report_answer import build_answer
    source = Obj(evidence_id="p", source=Obj(is_primary=True), url="https://example.org/filings/")
    passages = [dict(evidence_id="p", text=label, published_at=date,
        relevance="DIRECTLY_RELEVANT", content_role="FINANCIAL_STATEMENT")
        for label, date in [("older", "2026-07-30Z"), ("undated", None), ("newer", "2026-11-03Z")]]
    report = Obj(agent="scout", evidence=Obj(primary=[source], independent=[], community=[]),
                 evidence_workbench={"passages": passages}, next_steps=[])
    assert [p["text"] for p in build_answer(report, {})["observations"]] == ["newer", "older", "undated"]
