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
