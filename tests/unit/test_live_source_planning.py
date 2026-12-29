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
