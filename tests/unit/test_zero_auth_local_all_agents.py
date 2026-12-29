"""TDD suite extending opt-in zero-auth local social discovery to all agents."""

import subprocess
from types import SimpleNamespace

import pytest

from backend.services.research.platform_selection import select_platform_queries
from backend.services.research.research_models import EvidenceItem, ResearchRequest


@pytest.mark.parametrize("domain", ["trending", "financial", "brand", "personal", "fact_check"])
def test_select_platform_queries_enables_social_for_all_domains_when_opted_in(monkeypatch, domain):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    rows = [
        {"channel": "twitter", "operation": "profile", "query_text": "Target"},
        {"channel": "twitter", "operation": "search", "query_text": "Target"},
        {"channel": "reddit", "operation": "search", "query_text": "Target"},
        {"channel": "youtube", "operation": "search", "query_text": "Target"},
    ]
    chosen, decisions = select_platform_queries(ResearchRequest(target="Target", domain=domain), rows)
    assert [(r["channel"], r["operation"]) for r in chosen] == [
        ("twitter", "search"), ("reddit", "search"), ("youtube", "search")
    ]
    assert all(d["status"] == "SELECTED_ZERO_AUTH_LOCAL" for d in decisions if d["operation"] == "search")

    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "false")
    chosen2, dec2 = select_platform_queries(ResearchRequest(target="Target", domain=domain), rows)
    assert [(r["channel"], r["operation"]) for r in chosen2] == [
        ("twitter", "search"), ("youtube", "search")
    ]
    assert next(d for d in dec2 if d["channel"] == "reddit")["status"] == "PERMISSION_REQUIRED"


@pytest.mark.parametrize(
    "agent,domain,query",
    [
        ("scout", "financial", "Nvidia quarterly results"),
        ("brandshield", "brand", "Nike counterfeit shoes"),
        ("personal_watch", "personal", "Satya Nadella statement"),
        ("research_agent", "fact_check", "India banned solar panel imports from China"),
        ("trending", "trending", "Deepika Padukone"),
    ],
)
def test_source_planner_adds_reddit_twitter_search_and_youtube_for_all_agents(monkeypatch, agent, domain, query):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    from backend.services.agent_reach.source_planner import SourcePlanningEngine

    plan = SourcePlanningEngine().plan(query, entity=query, domain=domain, agent=agent, use_llm=False)
    channel_ops = {(a.channel, a.operation) for a in plan.actions}
    assert ("reddit", "search") in channel_ops
    assert ("twitter", "search") in channel_ops
    assert ("youtube", "search") in channel_ops


def test_social_index_strips_ticker_and_handles_long_claim_sentences():
    from backend.infrastructure.acquisition.routing.social_handlers import fetch_google_news_social_index

    seen_urls = []

    def fake_rss(url, limit=50):
        seen_urls.append(url)
        return {
            "items": [
                {
                    "title": "Tata Motors Q3 EV sales grow - Reddit",
                    "link": "https://news.google.com/rss/articles/tm1",
                    "published": "Fri, 25 Dec 2026 04:00:00 GMT",
                    "summary": "Discussion of Tata Motors earnings.",
                    "publisher_source_url": "https://www.reddit.com",
                    "publisher_name": "Reddit",
                },
                {
                    "title": "Unrelated recipe thread - Reddit",
                    "link": "https://news.google.com/rss/articles/tm2",
                    "published": "Fri, 25 Dec 2026 05:00:00 GMT",
                    "summary": "Cooking pasta.",
                    "publisher_source_url": "https://www.reddit.com",
                    "publisher_name": "Reddit",
                },
            ],
            "transport": {"http_status": 200},
        }

    frags = fetch_google_news_social_index("reddit", "Tata Motors (TATAMOTORS.NS)", limit=5, rss_reader=fake_rss)
    assert "TATAMOTORS" not in seen_urls[0]
    assert [f.title for f in frags] == ["Tata Motors Q3 EV sales grow - Reddit"]

    def fake_claim_rss(url, limit=50):
        return {
            "items": [
                {
                    "title": "Debate: did India restrict solar panel imports from China? - X",
                    "link": "https://news.google.com/rss/articles/c1",
                    "published": "Thu, 24 Dec 2026 12:00:00 GMT",
                    "summary": "Policy thread on solar imports from China in India.",
                    "publisher_source_url": "https://x.com",
                    "publisher_name": "X",
                },
                {
                    "title": "Weekend cricket highlights - X",
                    "link": "https://news.google.com/rss/articles/c2",
                    "published": "Fri, 25 Dec 2026 01:00:00 GMT",
                    "summary": "Match score.",
                    "publisher_source_url": "https://x.com",
                    "publisher_name": "X",
                },
            ],
            "transport": {"http_status": 200},
        }

    claim_frags = fetch_google_news_social_index(
        "twitter",
        "India has banned all solar panel imports from China since January 2025",
        limit=5,
        rss_reader=fake_claim_rss,
    )
    assert [f.title for f in claim_frags] == ["Debate: did India restrict solar panel imports from China? - X"]


def test_collect_social_signals_normalizes_and_sorts_newest_first(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    from backend.services.research.social_signals import collect_social_signals

    older_rd = EvidenceItem(
        id="rd1",
        canonical_url="https://news.google.com/rss/articles/rd1",
        title="Tata Motors forum thread - Reddit",
        snippet="Community note",
        channel="reddit",
        source_name="Reddit",
        published_at="2026-12-20T08:00:00+00:00",
        content_depth="FEED_ENTRY_SUMMARY",
        native_backend_id="google-news-rss-social-index",
        metadata={"is_social_index_lead": True},
    )
    newer_yt = EvidenceItem(
        id="yt1",
        canonical_url="https://www.youtube.com/watch?v=abc",
        title="Tata Motors earnings breakdown",
        snippet="Video metadata",
        channel="youtube",
        source_name="YouTube",
        published_at="2026-12-25T06:00:00+00:00",
        content_depth="VIDEO_METADATA",
        native_backend_id="yt-dlp",
        metadata={"is_direct_platform_url": True},
    )
    news_item = EvidenceItem(
        id="n1",
        canonical_url="https://reuters.com/tata",
        title="Tata Motors reports earnings",
        snippet="Article body",
        channel="news",
        source_name="Reuters",
        published_at="2026-12-25T09:00:00+00:00",
        content_depth="ARTICLE_BODY",
    )
    res = SimpleNamespace(candidates=[older_rd, newer_yt, news_item], evidence=[news_item])
    signals = collect_social_signals(res)
    assert [s["platform"] for s in signals] == ["youtube", "reddit"]
    assert signals[0]["source_role"] == "COMMENTARY"
    assert signals[1]["source_role"] == "COMMUNITY"
    assert signals[1]["metadata"]["virality_measured"] is False
    assert "not acquired" in signals[1]["metadata"]["honest_disclosure"]

    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "false")
    assert collect_social_signals(SimpleNamespace(candidates=[news_item], evidence=[news_item])) == []


def test_harvesting_keeps_authoritative_and_local_social_slots(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    from backend.services.research.harvesting import select_optional_queries

    plan = [
        {"channel": "sec_edgar", "operation": "search", "query_text": "Nvidia"},
        {"channel": "fact_check", "operation": "search", "query_text": "Nvidia"},
        {"channel": "twitter", "operation": "search", "query_text": "Nvidia"},
        {"channel": "reddit", "operation": "search", "query_text": "Nvidia"},
        {"channel": "youtube", "operation": "search", "query_text": "Nvidia"},
    ]
    chosen = select_optional_queries(plan, local_social=True)
    channels = [r["channel"] for r in chosen]
    assert "sec_edgar" in channels
    assert "fact_check" in channels
    assert {"twitter", "reddit", "youtube"}.issubset(channels)


def test_reddit_local_strips_investor_discussion_and_does_not_timeout_on_empty(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    from unittest.mock import Mock
    from backend.infrastructure.acquisition.routing.social_handlers import SocialChannelHandlers

    router = Mock()
    seen_urls = []

    def fake_rss(url, limit=50):
        seen_urls.append(url)
        return {"items": [], "transport": {"http_status": 200}}

    router.executor.execute_rss_read.side_effect = fake_rss
    handler = SocialChannelHandlers(router)
    tel = {}
    frags = handler.execute("reddit", "Nvidia investor discussion", 5, "q1", "investor_discussion", "Nvidia investor discussion", tel)
    assert frags == []
    assert "investor" not in seen_urls[0].lower()
    assert tel["fallback_reason"] == "ZERO_AUTH_LOCAL_SOCIAL_EMPTY"
    router._fetch_reddit_subreddit_rss.assert_not_called()
    router._execute_web_search.assert_not_called()


def test_specialist_planning_keeps_all_three_local_social_channels(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    from backend.services.agent_reach.source_planner import SourcePlanningEngine
    from backend.services.research.specialist_planning import build_specialist_harvest_plan

    for domain, agent, target in (("brand", "brandshield", "Nike"), ("personal", "personal_watch", "Satya Nadella")):
        req = ResearchRequest(target=target, domain=domain, agent_name=agent)
        plan = SourcePlanningEngine().plan(target, entity=target, domain=domain, agent=agent, use_llm=False)
        rows, diag = build_specialist_harvest_plan(req, plan)
        assert diag["optional_limit"] == 3
        optional_channels = {r["channel"] for r in rows if r["channel"] in {"reddit", "twitter", "youtube"}}
        assert optional_channels == {"reddit", "twitter", "youtube"}


def test_unified_report_renderer_renders_social_signals_safely():
    script = r"""
const { renderSocialSignals } = require('./frontend/unified-report-renderer.js');
if (typeof renderSocialSignals !== 'function') {
  throw new Error('renderSocialSignals missing');
}
if (renderSocialSignals({ social_signals: [] }) !== '') {
  throw new Error('empty social_signals must render empty string');
}
const html = renderSocialSignals({
  social_signals: [
    {
      platform: 'reddit',
      source: 'Reddit',
      title: 'Test <script>alert(1)</script> thread',
      snippet: 'Community snippet',
      url: 'https://news.google.com/rss/articles/ok',
      published_at: '2026-12-25T03:00:00Z',
      source_role: 'COMMUNITY',
      metadata: { honest_disclosure: 'Indexed public feed lead via Google News RSS; full post/thread body was not acquired.' }
    },
    {
      platform: 'twitter',
      source: 'X',
      title: 'Bad link post',
      snippet: 'Snippet',
      url: 'javascript:alert(1)',
      published_at: '2026-12-24T03:00:00Z',
      source_role: 'COMMUNITY',
      metadata: { honest_disclosure: 'Indexed public feed lead via Google News RSS; full post/thread body was not acquired.' }
    }
  ]
});
if (!html.includes('ur-social-signals')) throw new Error('missing section id');
if (html.includes('<script>')) throw new Error('XSS not escaped');
if (html.includes('javascript:')) throw new Error('unsafe URL not blocked');
if (!html.includes('REDDIT') || !html.includes('TWITTER / X')) throw new Error('missing filter chips');
console.log('NODE_OK');
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "NODE_OK" in proc.stdout
