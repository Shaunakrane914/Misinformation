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
    assert {"https://openai.com/news/rss.xml", "https://techcrunch.com/tag/openai/feed/"} <= urls
    assert "https://techcrunch.com/tag/openai/feed/" not in _reads(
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
