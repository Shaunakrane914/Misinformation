"""Wave 3 TDD unit tests for backend/services/rss_ingestion.py (AEGIS-P3-004)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from backend.services import rss_ingestion


def test_parse_rss_extracts_bounded_items():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item><title>Headline One</title><link>https://example.org/1</link></item>
      <item><title>Headline Two</title><link>https://example.org/2</link></item>
    </channel></rss>"""
    items = rss_ingestion._parse_rss(xml)
    assert len(items) == 2
    assert items[0] == {"title": "Headline One", "link": "https://example.org/1"}


def test_submit_claim_deduplicates_without_double_inserting(monkeypatch):
    """_submit_claim must delegate once to ClaimIngestionAgent without double-inserting into DB."""
    from backend.agents.claim_ingestion_agent import ClaimIngestionAgent

    ingest_calls = []
    worker_calls = []

    def fake_ingest(self, claim_text, source_url=None):
        ingest_calls.append((claim_text, source_url))
        is_new = len(ingest_calls) == 1
        return {
            "claim_id": "uuid-rss-1",
            "claim_hash": "hash-rss-1",
            "normalized_text": claim_text.lower(),
            "status": "pending",
            "is_new": is_new,
        }

    async def fake_worker(claim_id):
        worker_calls.append(claim_id)

    insert_spy = MagicMock(side_effect=AssertionError("rss_ingestion must not call db.insert_claim directly after agent.ingest()"))

    monkeypatch.setattr(ClaimIngestionAgent, "ingest", fake_ingest)
    monkeypatch.setattr("backend.db.database.insert_claim", insert_spy)
    monkeypatch.setattr(rss_ingestion, "_run_worker", fake_worker)

    async def run():
        ok1 = await rss_ingestion._submit_claim(None, "Breaking Market Headline", "https://example.org/a")
        ok2 = await rss_ingestion._submit_claim(None, "Breaking Market Headline", "https://example.org/a")
        if rss_ingestion._active_tasks:
            await asyncio.gather(*tuple(rss_ingestion._active_tasks))
        return ok1, ok2

    ok1, ok2 = asyncio.run(run())
    assert ok1 is True
    assert ok2 is False
    assert worker_calls == ["uuid-rss-1"]
    assert len(rss_ingestion._active_tasks) == 0


def test_direct_feeds_only_admit_recent_first_party_articles(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime
    from backend.infrastructure.acquisition.network import http

    now = datetime.now(UTC)
    def fetch(url, **kwargs):
        assert kwargs["max_attempts"] == 1 and kwargs["max_redirects"] == 0
        host = dict(rss_ingestion.PUBLISHER_FEEDS)[url]
        entries = [
            (host, "yesterday", 24), (host, "old", 60), (host, "future", -12),
            (host + ".elsewhere.net", "wrong", 1), (host, "newer", 6), (host, "newest", 2),
            ("person@" + host, "credentials", 1),
        ]
        xml = "<rss><channel>" + "".join(
            f"<item><title>{title}</title><link>https://{domain}/{title}</link>"
            f"<pubDate>{format_datetime(now - timedelta(hours=age))}</pubDate></item>"
            for domain, title, age in entries) + "</channel></rss>"
        return http.BoundedHTTPResponse(xml.encode(), url, 200, "application/rss+xml", {}, 1, 1)

    monkeypatch.setattr(http, "fetch_public_http", fetch)
    monkeypatch.setattr(rss_ingestion, "MAX_ITEMS_PER_FEED", 5)
    monkeypatch.delenv("AEGIS_SOURCE_ALLOWED_FAMILIES", raising=False)
    for url, host in rss_ingestion.PUBLISHER_FEEDS:
        result = rss_ingestion._publisher_items(url, host)
        assert [item["title"] for item in result] == ["newest", "newer"]
    assert rss_ingestion._publisher_items("https://elsewhere.net/feed", "elsewhere.net") == []


def test_extra_feeds_rotate_without_growing_queue(monkeypatch):
    seen = []
    async def submit(_client, title, link):
        seen.append(title)
        return True

    async def pause(seconds):
        if seconds == rss_ingestion.INTERVAL_SECONDS and len(seen) >= 6:
            raise asyncio.CancelledError()

    async def run():
        try:
            await rss_ingestion.rss_ingestion_loop()
        except asyncio.CancelledError:
            pass

    monkeypatch.setenv("AEGIS_PUBLISHER_RSS", "true")
    monkeypatch.setattr(rss_ingestion, "MAX_ITEMS_PER_FEED", 1)
    monkeypatch.setattr(rss_ingestion, "_publisher_items", lambda url, host: [{"title":host, "link":url}])
    monkeypatch.setattr(rss_ingestion, "_fetch_feed", AsyncMock(return_value=[{"title":"common", "link":""}]))
    monkeypatch.setattr(rss_ingestion, "_submit_claim", submit)
    monkeypatch.setattr(asyncio, "sleep", pause)
    asyncio.run(run())
    assert seen == [rss_ingestion.PUBLISHER_FEEDS[i][1] if i is not None else "common" for i in [0, 1, None, 2, 3, None]]
