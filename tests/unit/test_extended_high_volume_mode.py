"""TDD suite for opt-in EXTENDED high-volume scraping and domain-aligned intelligence queries."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def test_extended_profile_allows_high_volume_without_weakening_deep_bounds():
    from backend.services.research.research_profiles import DEEP, EXTENDED, get_research_profile

    assert EXTENDED.max_reads >= 40
    assert EXTENDED.max_candidates >= 180
    assert EXTENDED.max_body_chars >= 60_000
    assert EXTENDED.max_capture_chars >= 1_500_000
    assert get_research_profile("EXTENDED").name == "EXTENDED"

    # Existing strict bounds on DEEP/STANDARD/QUICK remain intact.
    with pytest.raises(ValueError):
        replace(DEEP, max_reads=26)
    with pytest.raises(ValueError):
        replace(DEEP, max_host_reads=9)


def test_agent_objectives_prioritize_material_info_not_constant_factchecking():
    from backend.services.research.harvesting import _OBJECTIVES

    fin = " ".join(_OBJECTIVES["financial"]).lower()
    assert "ceo" in fin or "leadership" in fin
    assert "earnings" in fin and "product" in fin

    brand = " ".join(_OBJECTIVES["brand"]).lower()
    assert "launch" in brand or "strategy" in brand
    assert "review" in brand and "recall" in brand

    pers = " ".join(_OBJECTIVES["personal"]).lower()
    assert "biography" in pers or "career" in pers
    assert "interview" in pers and ("company" in pers or "strategy" in pers)
    assert "deepfake" not in pers

    trend = " ".join(_OBJECTIVES["trending"]).lower()
    assert "latest news" in trend
    assert "project deployment" not in trend


def test_local_social_limit_scales_up_in_high_volume_mode(monkeypatch):
    from backend.infrastructure.acquisition.routing.social_handlers import SocialChannelHandlers

    monkeypatch.setenv("AEGIS_LOCAL_ZERO_AUTH_SOCIAL", "true")
    monkeypatch.setenv("AEGIS_LOCAL_HIGH_VOLUME", "true")

    def fake_rss(url, limit=50):
        items = [
            {
                "title": f"Nvidia update item {i} - X",
                "link": f"https://news.google.com/rss/articles/x{i}",
                "published": f"Thu, {max(1, 25 - (i % 20)):02d} Dec 2026 10:00:00 GMT",
                "summary": "Nvidia news discussion",
                "publisher_source_url": "https://x.com",
                "publisher_name": "X",
            }
            for i in range(18)
        ]
        return {"items": items, "transport": {"http_status": 200}}

    router = Mock()
    router.executor.execute_rss_read.side_effect = fake_rss
    frags = SocialChannelHandlers(router).execute("twitter", "Nvidia", 15, "q1", "social_signal", "Nvidia", {})
    assert len(frags) == 15


def test_scrape_showcase_extracts_beyond_old_18_source_and_24_metric_caps(monkeypatch):
    from backend.services.research.scrape_showcase import build_scrape_showcase

    monkeypatch.setenv("AEGIS_LOCAL_HIGH_VOLUME", "true")
    sources = []
    for i in range(25):
        text = f"In Q{(i % 4) + 1} FY26, Company{i} generated ${10 + i}.5 billion, up {5 + i}% year over year."
        sources.append({
            "source_id": f"s{i}",
            "title": f"Report {i}",
            "canonical_url": f"https://example.com/r/{i}",
            "publisher_host": f"site{i}.example",
            "source_type": "ARTICLE_BODY",
            "content_depth": "ARTICLE_BODY",
            "http_status": 200,
            "word_count": len(text.split()),
            "utf8_bytes": len(text.encode("utf-8")),
            "raw_capture_sha256": f"{i:064x}",
            "qualification_status": "QUALIFIED",
            "qualification_reasons": [],
            "read_attempts": 1,
            "readable_text": text,
        })
    res = SimpleNamespace(
        evidence=[], candidates=[], telemetry={},
        research_corpus={"queries": [], "raw_acquisition_pool": {"sources": sources}},
    )
    out = build_scrape_showcase(res, target="Acme", domain="financial")
    assert len(out["extracted_intel"]["numbers_and_metrics"]) > 24
