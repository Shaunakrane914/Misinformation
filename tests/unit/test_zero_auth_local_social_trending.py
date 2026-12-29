"""TDD suite for opt-in zero-auth local social discovery on Trending."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from backend.services.agent_reach.channels import EvidenceFragment
from backend.services.research.platform_selection import select_platform_queries
from backend.services.research.research_models import EvidenceItem, ResearchRequest


def _req(domain="trending", target="Deepika Padukone"):
    return ResearchRequest(target=target, domain=domain)


def test_default_policy_still_excludes_social_channels(monkeypatch):
    monkeypatch.delenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", raising=False)
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    rows = [{"channel": ch, "operation": "search", "query_text": "Deepika Padukone"} for ch in ("reddit", "twitter", "youtube")]
    chosen, decisions = select_platform_queries(_req(), rows)
    assert chosen == []
    assert [d["channel"] for d in decisions] == ["reddit", "twitter", "youtube"]
    assert all("REQUIRED" in d["status"] for d in decisions)


def test_zero_auth_local_selects_trending_social_respecting_reddit_gate(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    rows = [{"channel": ch, "operation": "search", "query_text": "Deepika Padukone"} for ch in ("reddit", "twitter", "youtube")]

    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    chosen, decisions = select_platform_queries(_req("trending"), rows)
    assert [r["channel"] for r in chosen] == ["reddit", "twitter", "youtube"]
    assert all(d["status"] == "SELECTED_ZERO_AUTH_LOCAL" for d in decisions)

    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "false")
    chosen_no_reddit, decisions_no_reddit = select_platform_queries(_req("trending"), rows)
    assert [r["channel"] for r in chosen_no_reddit] == ["twitter", "youtube"]
    reddit_dec = next(d for d in decisions_no_reddit if d["channel"] == "reddit")
    assert reddit_dec["status"] == "PERMISSION_REQUIRED"


def test_source_planner_plans_reddit_twitter_youtube_for_trending_local(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    from backend.services.agent_reach.source_planner import SourcePlanningEngine

    engine = SourcePlanningEngine()
    plan = engine.plan("Deepika Padukone", entity="Deepika Padukone", domain="trending", agent="trending", use_llm=False)
    planned_channels = {a.channel for a in plan.actions}
    assert {"reddit", "twitter", "youtube"}.issubset(planned_channels)


def test_google_news_social_index_validates_host_and_sorts_newest(monkeypatch):
    from backend.infrastructure.acquisition.routing.social_handlers import fetch_google_news_social_index

    def fake_rss_read(url, limit=15):
        return {
            "items": [
                {
                    "title": "Older Deepika Padukone Reddit thread - Reddit",
                    "link": "https://news.google.com/rss/articles/old",
                    "published": "Tue, 20 Sep 2022 07:00:00 GMT",
                    "summary": "Older discussion",
                    "source_url": "https://www.reddit.com",
                    "source_title": "Reddit",
                },
                {
                    "title": "Spoofed Deepika Padukone site - Reddit",
                    "link": "https://news.google.com/rss/articles/spoof",
                    "published": "Fri, 25 Dec 2026 05:00:00 GMT",
                    "summary": "Should be rejected",
                    "source_url": "https://reddit.com.evil.test",
                    "source_title": "Reddit",
                },
                {
                    "title": "Missing Deepika Padukone source host - Reddit",
                    "link": "https://news.google.com/rss/articles/missing",
                    "published": "Fri, 25 Dec 2026 06:00:00 GMT",
                    "summary": "Should be rejected",
                    "source_url": "",
                    "source_title": "Reddit",
                },
                {
                    "title": "Newest Deepika Padukone Reddit thread - Reddit",
                    "link": "https://news.google.com/rss/articles/new",
                    "published": "Fri, 25 Dec 2026 03:19:53 GMT",
                    "summary": "Fresh discussion",
                    "source_url": "https://old.reddit.com",
                    "source_title": "Reddit",
                },
                {
                    "title": "Newest Deepika Padukone Reddit thread - Reddit",
                    "link": "https://news.google.com/rss/articles/dup",
                    "published": "Fri, 25 Dec 2026 03:00:00 GMT",
                    "summary": "Duplicate title",
                    "source_url": "https://www.reddit.com",
                    "source_title": "Reddit",
                },
            ],
            "transport": {"http_status": 200, "endpoint": url},
        }

    frags = fetch_google_news_social_index(
        "reddit", "Deepika Padukone", limit=5,
        query_id="q1", query_class="community_discussion", query_text="Deepika Padukone",
        rss_reader=fake_rss_read,
    )
    assert [f.title for f in frags] == [
        "Newest Deepika Padukone Reddit thread - Reddit",
        "Older Deepika Padukone Reddit thread - Reddit",
    ]
    first = frags[0]
    assert first.channel_name == "reddit"
    assert first.platform == "reddit"
    assert first.content_depth == "FEED_ENTRY_SUMMARY"
    assert first.native_backend_id == "google-news-rss-social-index"
    assert first.raw_metadata["is_social_index_lead"] is True
    assert first.raw_metadata["virality_measured"] is False
    assert first.raw_metadata["is_direct_platform_url"] is False
    assert first.raw_metadata["publisher_source_url"] == "https://old.reddit.com"


def test_reddit_local_falls_back_on_404_not_on_403(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("REDDIT_APPROVED_ACCESS", "true")
    from backend.infrastructure.acquisition.network.http import ProviderHTTPError
    from backend.infrastructure.acquisition.routing.social_handlers import SocialChannelHandlers

    router = Mock()
    router.use_arctic_shift = True
    router.use_social_url_discovery = False
    router.executor.execute_rss_read.return_value = {
        "items": [{
            "title": "Deepika Padukone discussion - Reddit",
            "link": "https://news.google.com/rss/articles/r1",
            "published": "Fri, 25 Dec 2026 03:19:53 GMT",
            "summary": "Thread snippet",
            "source_url": "https://www.reddit.com",
            "source_title": "Reddit",
        }],
        "transport": {"http_status": 200},
    }
    handler = SocialChannelHandlers(router)
    tel = {}
    frags = handler.execute("reddit", "Deepika Padukone", 5, "q1", "community", "Deepika Padukone", tel)
    assert len(frags) == 1
    assert frags[0].native_backend_id == "google-news-rss-social-index"
    assert tel["status"] == "SUCCESS"
    # Keyword local mode must skip dead sunset subreddit RSS completely.
    router._fetch_reddit_subreddit_rss.assert_not_called()

    # Non-local mode still propagates HTTP 403 and never falls back.
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "false")
    router._fetch_reddit_subreddit_rss.side_effect = ProviderHTTPError(
        "Provider HTTP 403", endpoint="https://www.reddit.com/r/test/.rss", status_code=403
    )
    with pytest.raises(ProviderHTTPError):
        handler.execute("reddit", "Deepika Padukone", 5, "q2", "community", "Deepika Padukone", {})


def test_json_ld_strips_unpaired_utf16_surrogates():
    from bs4 import BeautifulSoup
    from backend.infrastructure.acquisition.adapters.web.page_extraction import _declared_json_ld

    html = '<script type="application/ld+json">{"@type":"NewsArticle","articleBody":"Hello \\ud83d world"}</script>'
    parsed = _declared_json_ld(BeautifulSoup(html, "html.parser"))
    assert len(parsed) == 1
    body = parsed[0]["articleBody"]
    assert not any(0xD800 <= ord(c) <= 0xDFFF for c in body)
    body.encode("utf-8")


def test_safe_orjson_response_handles_surrogates():
    from backend.main import _DEFAULT_RESPONSE_CLASS

    resp = _DEFAULT_RESPONSE_CLASS({"bad": "Hello \ud83d world"})
    assert b"Hello" in resp.body
    resp.body.decode("utf-8")


def test_google_news_social_index_filters_to_query_tokens():
    from backend.infrastructure.acquisition.routing.social_handlers import fetch_google_news_social_index

    def fake_rss_read(url, limit=40):
        return {
            "items": [
                {
                    "title": "King Movie Review - Sucharita Tyagi - YouTube",
                    "link": "https://news.google.com/rss/articles/unrelated",
                    "published": "Thu, 24 Dec 2026 21:21:38 GMT",
                    "summary": "Review of SRK movie",
                    "publisher_source_url": "https://www.youtube.com",
                    "publisher_name": "YouTube",
                },
                {
                    "title": "KING Official Trailer | Deepika Padukone - YouTube",
                    "link": "https://news.google.com/rss/articles/match",
                    "published": "Wed, 23 Dec 2026 09:30:11 GMT",
                    "summary": "Deepika Padukone trailer",
                    "publisher_source_url": "https://www.youtube.com",
                    "publisher_name": "YouTube",
                },
            ],
            "transport": {"http_status": 200},
        }

    frags = fetch_google_news_social_index(
        "youtube", "Deepika Padukone", limit=5, rss_reader=fake_rss_read
    )
    assert [f.title for f in frags] == ["KING Official Trailer | Deepika Padukone - YouTube"]


def test_twitter_local_keyword_uses_google_news_social_index_directly(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    from backend.infrastructure.acquisition.routing.social_handlers import SocialChannelHandlers

    router = Mock()
    router.use_fxtwitter = True
    router.use_social_url_discovery = True
    router.executor.execute_rss_read.return_value = {
        "items": [{
            "title": "Deepika Padukone reaction - X",
            "link": "https://news.google.com/rss/articles/x1",
            "published": "Thu, 24 Dec 2026 05:27:59 GMT",
            "summary": "Post snippet",
            "source_url": "https://x.com",
            "source_title": "X",
        }],
        "transport": {"http_status": 200},
    }
    handler = SocialChannelHandlers(router)
    tel = {}
    frags = handler.execute("twitter", "Deepika Padukone", 5, "q1", "trend_signal", "Deepika Padukone", tel)
    assert len(frags) == 1
    assert frags[0].platform == "twitter"
    assert frags[0].native_backend_id == "google-news-rss-social-index"
    router._fetch_fxtwitter_profile.assert_not_called()
    router._execute_web_search.assert_not_called()


def test_youtube_local_merges_ytdlp_and_dated_google_news_rss(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    from backend.infrastructure.acquisition.routing.standard_handlers import StandardChannelHandlers

    router = Mock()
    router.executor.execute_youtube_search.return_value = {
        "items": [{"id": "abc123", "title": "KING Official Trailer Deepika Padukone", "url": "https://www.youtube.com/watch?v=abc123"}],
        "transport": {"network_observed_this_attempt": True},
    }
    router.normalizer.normalize_youtube_search.return_value = [
        EvidenceFragment(
            platform="youtube",
            title="KING Official Trailer Deepika Padukone",
            content="KING Official Trailer Deepika Padukone",
            url="https://www.youtube.com/watch?v=abc123",
            published="",
            channel_name="youtube",
            content_depth="VIDEO_METADATA",
            native_backend_id="yt-dlp",
        )
    ]
    router.executor.execute_rss_read.return_value = {
        "items": [
            {
                "title": "KING Official Trailer Deepika Padukone - YouTube",
                "link": "https://news.google.com/rss/articles/yt1",
                "published": "Wed, 23 Dec 2026 09:30:11 GMT",
                "summary": "Trailer",
                "source_url": "https://www.youtube.com",
                "source_title": "YouTube",
            },
            {
                "title": "Deepika Padukone Interview Clip - YouTube",
                "link": "https://news.google.com/rss/articles/yt2",
                "published": "Thu, 24 Dec 2026 10:00:00 GMT",
                "summary": "Interview",
                "source_url": "https://www.youtube.com",
                "source_title": "YouTube",
            },
        ],
        "transport": {"http_status": 200},
    }
    handler = StandardChannelHandlers(router)
    tel = {}
    frags = handler.execute("youtube", "Deepika Padukone", 5, "q1", "video", "Deepika Padukone", tel)
    assert len(frags) == 2
    assert frags[0].title == "Deepika Padukone Interview Clip - YouTube"
    assert frags[1].url == "https://www.youtube.com/watch?v=abc123"
    assert "2026" in frags[1].published
    assert frags[1].raw_metadata["is_direct_platform_url"] is True


def test_trending_agent_surfaces_social_leads_without_inflating_findings(monkeypatch):
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    from backend.agents.trending.agent import TrendingAgent

    article = EvidenceItem(
        id="ev_art_1",
        canonical_url="https://example.com/news/deepika-padukone",
        title="Deepika Padukone announces film slate",
        content="Deepika Padukone announced a new film slate according to the studio release.",
        relevant_excerpt="Deepika Padukone announced a new film slate.",
        snippet="Deepika Padukone announced a new film slate.",
        channel="news",
        source_name="Example News",
        published_at="2026-12-24T10:00:00+00:00",
        content_depth="ARTICLE_BODY",
        metadata={"layer2_eligible": True, "read_success": True},
    )
    reddit_lead = EvidenceItem(
        id="ev_rd_1",
        canonical_url="https://news.google.com/rss/articles/rd1",
        title="Why Deepika Padukone trended today - Reddit",
        content="Why Deepika Padukone trended today - Reddit",
        snippet="Community thread on Deepika Padukone.",
        channel="reddit",
        source_name="Reddit",
        published_at="2026-12-25T03:19:53+00:00",
        content_depth="FEED_ENTRY_SUMMARY",
        native_backend_id="google-news-rss-social-index",
        metadata={"is_social_index_lead": True, "honest_disclosure": "Indexed public feed lead via Google News RSS; full post/thread body was not acquired.", "virality_measured": False},
    )
    fake_result = SimpleNamespace(
        evidence=[article],
        candidates=[article, reddit_lead],
        findings=[{"finding_id": "f1", "statement": "Article-backed finding"}],
        contradictions=[],
        research_corpus={},
        telemetry={"channel_health": {"news": "SUCCESS", "reddit": "SUCCESS"}, "deep_read_success": 1},
    )
    agent = TrendingAgent(client=None)
    with patch("backend.agents.trending.agent.research_engine.investigate", return_value=fake_result):
        out = agent.scan("Deepika Padukone")
    assert out["platform_breakdown"].get("reddit") == 1
    assert len(out["sources"]["fan_wars"]) == 1
    assert len(out["social_signals"]) == 1
    assert out["findings"] == [{"finding_id": "f1", "statement": "Article-backed finding"}]
    assert out["evidence"][0]["platform"] == "reddit"
    assert out["evidence"][0]["metadata"]["is_social_index_lead"] is True
