"""TDD regression suite for systemic acquisition, pacing, adapter, and specialist qualification root causes."""

import json
import time
from unittest.mock import patch

from backend.infrastructure.acquisition.network.http import BoundedHTTPResponse
from backend.services.research.research_models import EvidenceItem, ResearchRequest


def test_host_control_spaces_requests_and_trips_cooldown():
    from backend.infrastructure.acquisition.network.host_control import (
        host_cooldown_remaining,
        record_host_failure,
        record_host_success,
        reset_host_control,
        wait_for_host_slot,
    )

    reset_host_control()
    t0 = time.monotonic()
    wait_for_host_slot("news.google.com", min_interval=0.06)
    wait_for_host_slot("news.google.com", min_interval=0.06)
    assert time.monotonic() - t0 >= 0.05

    # TLS handshake timeout trips cooldown on dead upstream (e.g. api.gdeltproject.org)
    record_host_failure("api.gdeltproject.org", is_tls_timeout=True)
    assert host_cooldown_remaining("api.gdeltproject.org") > 60.0

    # 429 honors Retry-After cleanly
    record_host_failure("news.google.com", status_code=429, retry_after=15.0)
    rem = host_cooldown_remaining("news.google.com")
    assert 10.0 <= rem <= 20.0

    record_host_success("news.google.com")
    assert host_cooldown_remaining("news.google.com") == 0.0
    reset_host_control()


def test_substack_unwraps_dict_posts_response_and_handles_rss_fallback():
    from backend.infrastructure.acquisition.adapters.news.substack import SubstackAdapter

    payload = {
        "posts": [
            {
                "id": 9,
                "title": "Satya Nadella on AI infrastructure",
                "slug": "satya-nadella-ai",
                "subtitle": "How Microsoft plans frontier capex.",
                "post_date": "2026-12-20T09:00:00Z",
                "canonical_url": "https://stratechery.substack.com/p/satya-nadella-ai",
            }
        ],
        "nextCursor": "abc",
    }
    resp = BoundedHTTPResponse(
        body=json.dumps(payload).encode("utf-8"),
        endpoint="https://stratechery.substack.com/api/v1/posts",
        status_code=200,
        content_type="application/json",
        headers={},
        latency_ms=20,
        attempts=1,
    )
    with patch("backend.infrastructure.acquisition.adapters.news.substack.fetch_public_http", return_value=resp), \
         patch("backend.infrastructure.acquisition.adapters.news.substack.validate_url_safe", return_value=(True, "")):
        items = SubstackAdapter().discover("Satya Nadella", limit=2)
    assert len(items) >= 1
    assert "Satya Nadella on AI infrastructure" in items[0].title


def test_news_wires_falls_back_to_host_validated_wire_rss_search():
    from backend.infrastructure.acquisition.adapters.news.wires_adapter import NewswireAdapter

    empty_bbc = BoundedHTTPResponse(
        body=b"<rss><channel><title>BBC</title></channel></rss>",
        endpoint="https://feeds.bbci.co.uk/news/world/rss.xml",
        status_code=200,
        content_type="application/xml",
        headers={},
        latency_ms=15,
        attempts=1,
    )
    gnews_wire_rss = BoundedHTTPResponse(
        body=b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel><title>Google News</title>
          <item>
            <title>Nike quarterly revenue beats estimates - Reuters</title>
            <link>https://news.google.com/rss/articles/reuters_nike</link>
            <pubDate>Thu, 24 Dec 2026 10:00:00 GMT</pubDate>
            <source url="https://www.reuters.com">Reuters</source>
          </item>
          <item>
            <title>Nike sneaker rumor - RandomBlog</title>
            <link>https://news.google.com/rss/articles/blog_nike</link>
            <pubDate>Thu, 24 Dec 2026 11:00:00 GMT</pubDate>
            <source url="https://randomblog.example.com">RandomBlog</source>
          </item>
        </channel></rss>""",
        endpoint="https://news.google.com/rss/search",
        status_code=200,
        content_type="application/xml",
        headers={},
        latency_ms=25,
        attempts=1,
    )

    def fake_fetch(url, **_kwargs):
        return gnews_wire_rss if "news.google.com" in url else empty_bbc

    with patch("backend.infrastructure.acquisition.adapters.news.wires_adapter.fetch_public_http", side_effect=fake_fetch):
        items = NewswireAdapter().discover("Nike", limit=3)
    assert len(items) == 1
    assert "Nike quarterly revenue" in items[0].title
    assert items[0].metadata["discovery_only"] is True
    assert items[0].metadata["linked_article_retrieved"] is False


def test_factcheck_feed_fallback_filters_relevance_and_validates_host():
    from backend.infrastructure.acquisition.adapters.factcheck.factcheck_adapter import FactCheckAdapter

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Google News</title>
      <item>
        <title>Does tryptophan in turkey make you tired? - PolitiFact</title>
        <link>https://news.google.com/rss/articles/irrel</link>
        <pubDate>Thu, 24 Dec 2026 10:00:00 GMT</pubDate>
        <source url="https://www.politifact.com">PolitiFact</source>
      </item>
      <item>
        <title>TikTok misinformation about children melatonin use - FactCheck.org</title>
        <link>https://news.google.com/rss/articles/rel</link>
        <pubDate>Thu, 24 Dec 2026 12:00:00 GMT</pubDate>
        <source url="https://www.factcheck.org">FactCheck.org</source>
      </item>
      <item>
        <title>Children melatonin TikTok claim - FakeBlog</title>
        <link>https://news.google.com/rss/articles/spoof</link>
        <pubDate>Thu, 24 Dec 2026 13:00:00 GMT</pubDate>
        <source url="https://factcheck.org.evil.test">FakeBlog</source>
      </item>
    </channel></rss>"""
    resp = BoundedHTTPResponse(
        body=rss_xml,
        endpoint="https://news.google.com/rss/search",
        status_code=200,
        content_type="application/xml",
        headers={},
        latency_ms=20,
        attempts=1,
    )
    with patch("backend.infrastructure.acquisition.adapters.factcheck.factcheck_adapter.fetch_public_http", return_value=resp):
        items = FactCheckAdapter()._discover_feed_fallback("melatonin tiktok children", limit=5)
    assert [i.title for i in items] == ["TikTok misinformation about children melatonin use - FactCheck.org"]
    assert items[0].metadata["discovery_basis"] == "ACCREDITED_FACTCHECK_RSS_NOT_CLAIMREVIEW_API"
    assert items[0].metadata.get("textual_rating") is None


def test_expanded_query_uses_zero_auth_factcheck_rss_and_avoids_dead_gdelt(monkeypatch):
    from backend.infrastructure.acquisition.adapters.expanded_catalog import expanded_query
    from backend.infrastructure.acquisition.network.host_control import record_host_failure, reset_host_control

    reset_host_control()
    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.delenv("GOOGLE_FACTCHECK_API_KEY", raising=False)

    fc = expanded_query(ResearchRequest(target="Nvidia AI chips", domain="fact_check"))
    assert fc is not None
    assert fc["query_text"] == "factcheck_rss|Nvidia AI chips"

    record_host_failure("api.gdeltproject.org", is_tls_timeout=True)
    tr = expanded_query(ResearchRequest(target="Deepika Padukone", domain="trending"))
    assert tr is not None
    assert tr["query_text"] == "news_wires|Deepika Padukone"
    reset_host_control()


def test_harvest_pipeline_does_not_pass_boilerplate_intent_to_specialist_gate():
    from pathlib import Path

    src = Path("backend/application/research/harvest_pipeline.py").read_text(encoding="utf-8")
    assert 'matches_specialist_body(item, request.extra_params.get("claim_text") or request.intent,' not in src
    assert 'matches_specialist_body(item, request.extra_params.get("claim_text") or "",' in src
