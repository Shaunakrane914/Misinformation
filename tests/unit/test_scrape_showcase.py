"""TDD suite for Scrape Showcase, deterministic offset-grounded NLP extraction, and adapter fixes."""

import subprocess
from types import SimpleNamespace

from backend.services.research.research_models import ResearchRequest


def _sample_research_res():
    article_text = (
        "On 24 December 2026, Microsoft reported revenue of $72.4 billion, up 16% year over year "
        "in Q2 FY27. Satya Nadella said \"AI agents will reshape enterprise workflows faster than "
        "anyone expected.\" Earlier in April 2026, OpenAI and Nvidia expanded their partnership "
        "with a ₹1,200 crore data center investment in Hyderabad."
    )
    wiki_text = (
        "Satya Narayana Nadella (born 19 August 1967) is an Indian-American business executive who is the chairman and "
        "chief executive officer of Microsoft, succeeding Steve Ballmer in 2014."
    )
    pool_sources = [
        {
            "source_id": "src_art_1",
            "title": "Satya Nadella warns of permanent AI tax",
            "canonical_url": "https://example.com/news/nadella-ai",
            "source_url": "https://example.com/news/nadella-ai",
            "publisher_host": "example.com",
            "source_type": "ARTICLE_BODY",
            "content_depth": "ARTICLE_BODY",
            "acquisition_method": "scrapling_http",
            "http_status": 200,
            "word_count": len(article_text.split()),
            "utf8_bytes": len(article_text.encode("utf-8")),
            "raw_capture_sha256": "a" * 64,
            "qualification_status": "REJECTED",
            "qualification_reasons": ["REQUESTED_TASK_NOT_OBSERVED_IN_BODY"],
            "published_at": "2026-12-24T10:00:00+00:00",
            "extraction_status": "EXTRACTED",
            "read_attempts": 1,
            "readable_text": article_text,
        },
        {
            "source_id": "src_wiki_1",
            "title": "Satya Nadella (Encyclopedic Entry)",
            "canonical_url": "https://en.wikipedia.org/wiki/Satya_Nadella",
            "source_url": "https://en.wikipedia.org/wiki/Satya_Nadella",
            "publisher_host": "en.wikipedia.org",
            "source_type": "BACKGROUND_REFERENCE",
            "content_depth": "REFERENCE_TEXT",
            "acquisition_method": "wikipedia_api",
            "http_status": 200,
            "word_count": len(wiki_text.split()),
            "utf8_bytes": len(wiki_text.encode("utf-8")),
            "raw_capture_sha256": "b" * 64,
            "qualification_status": "REJECTED",
            "qualification_reasons": ["GENERAL_BACKGROUND_ONLY"],
            "published_at": "",
            "extraction_status": "EXTRACTED",
            "read_attempts": 1,
            "readable_text": wiki_text,
        },
        {
            "source_id": "src_fail_1",
            "title": "Blocked interview page",
            "canonical_url": "https://blocked.example/interview",
            "source_url": "https://blocked.example/interview",
            "publisher_host": "blocked.example",
            "source_type": "BLOCKED_OR_FAILED",
            "content_depth": "UNKNOWN",
            "acquisition_method": "scrapling_http",
            "http_status": 403,
            "word_count": 0,
            "utf8_bytes": 0,
            "raw_capture_sha256": "",
            "qualification_status": "REJECTED",
            "qualification_reasons": ["HTTP_403"],
            "published_at": "",
            "extraction_status": "FAILED",
            "read_attempts": 1,
            "readable_text": "",
        },
    ]
    return SimpleNamespace(
        evidence=[],
        candidates=[],
        telemetry={"dossier_id": "R-2026-TEST", "payload_sha256": "c" * 64},
        research_corpus={
            "queries": [
                {"channel": "news", "status": "SUCCESS", "result_count_raw": 8, "result_count_normalized": 8, "latency_ms": 620, "query_text": "Satya Nadella"},
                {"channel": "twitter", "status": "SUCCESS", "result_count_raw": 5, "result_count_normalized": 5, "latency_ms": 980, "query_text": "Satya Nadella"},
            ],
            "raw_acquisition_pool": {"sources": pool_sources},
        },
    ), article_text


def test_build_scrape_showcase_surfaces_rejected_bodies_and_exact_funnel():
    from backend.services.research.scrape_showcase import build_scrape_showcase

    res, _ = _sample_research_res()
    out = build_scrape_showcase(res, target="Satya Nadella", domain="personal", social_signals=[{"platform": "twitter"}])
    funnel = out["funnel"]
    assert funnel["queries_planned"] == 2
    assert funnel["queries_succeeded"] == 2
    assert funnel["urls_discovered"] == 3
    assert funnel["pages_fetched"] == 3
    assert funnel["full_bodies_extracted"] == 1
    assert funnel["background_references"] == 1
    assert funnel["social_video_leads"] == 1
    assert funnel["qualified_sources"] == 0
    assert funnel["filtered_out_sources"] == 3
    assert funnel["unique_hosts"] == 3
    assert funnel["total_words_extracted"] > 40
    assert funnel["rejection_breakdown"]["REQUESTED_TASK_NOT_OBSERVED_IN_BODY"] == 1

    types = [s["source_type"] for s in out["scraped_sources"]]
    assert "ARTICLE_BODY" in types
    assert "BACKGROUND_REFERENCE" in types
    art = next(s for s in out["scraped_sources"] if s["source_type"] == "ARTICLE_BODY")
    assert "permanent AI tax" in art["title"]
    assert "72.4 billion" in art["preview_excerpt"]
    assert art["raw_capture_sha256"].startswith("aaaa")
    assert len(out["adapter_telemetry"]) == 2


def test_scrape_showcase_extracts_offset_grounded_numbers_quotes_dates_entities():
    from backend.services.research.scrape_showcase import build_scrape_showcase

    res, article_text = _sample_research_res()
    out = build_scrape_showcase(res, target="Satya Nadella", domain="personal")
    intel = out["extracted_intel"]

    metrics = intel["numbers_and_metrics"]
    values = [m["value"] for m in metrics]
    assert any("72.4 billion" in v for v in values)
    assert any("16%" in v for v in values)
    assert any("1,200 crore" in v for v in values)
    for m in metrics:
        assert m["verified"] is False
        assert m["extraction_method"] == "deterministic_regex_offset"
        if m["url"] == "https://example.com/news/nadella-ai":
            assert article_text[m["start"]:m["end"]] == m["value"]

    quotes = intel["attributed_quotes"]
    assert len(quotes) >= 1
    assert "AI agents will reshape" in quotes[0]["quote"]
    assert "Nadella" in quotes[0]["speaker"]
    assert article_text[quotes[0]["start"]:quotes[0]["end"]].strip('"“”') in quotes[0]["quote"]

    dates = intel["dated_events"]
    assert len(dates) >= 2
    assert "24 December 2026" in dates[0]["date_label"]

    entities = [e["name"] for e in intel["key_entities"]]
    assert "Steve Ballmer" in entities or "Microsoft" in entities
    assert "Satya Nadella" not in entities


def test_expanded_query_extracts_clean_ticker_for_yahoo_finance():
    from backend.infrastructure.acquisition.adapters.expanded_catalog import expanded_query

    row = expanded_query(ResearchRequest(target="Nvidia (NVDA)", domain="financial"))
    assert row is not None
    assert row["query_text"] == "yahoo_finance|NVDA"


def test_unified_report_renderer_renders_scrape_showcase_safely():
    script = r"""
const { renderScrapeShowcase } = require('./frontend/unified-report-renderer.js');
if (typeof renderScrapeShowcase !== 'function') throw new Error('renderScrapeShowcase missing');
if (renderScrapeShowcase({}) !== '') throw new Error('missing showcase must render empty');
const html = renderScrapeShowcase({
  scrape_showcase: {
    funnel: {
      queries_planned: 12, queries_succeeded: 12, urls_discovered: 53,
      pages_fetched: 13, full_bodies_extracted: 6, background_references: 1,
      social_video_leads: 10, qualified_sources: 0, filtered_out_sources: 13,
      total_words_extracted: 4200, total_bytes_captured: 28000, unique_hosts: 11,
      payload_sha256: 'abcdef1234567890',
      rejection_breakdown: { GENERAL_BACKGROUND_ONLY: 1 }
    },
    adapter_telemetry: [
      { channel: 'news', status: 'SUCCESS', result_count_raw: 8, result_count_normalized: 8, latency_ms: 620 }
    ],
    extracted_intel: {
      numbers_and_metrics: [{ value: '$72.4 billion', context: 'Microsoft reported $72.4 billion <script>x</script>', url: 'https://example.com/a', host: 'example.com', start: 19, end: 32, verified: false }],
      attributed_quotes: [{ quote: 'AI agents reshape work.', speaker: 'Satya Nadella', url: 'https://example.com/a', host: 'example.com', start: 0, end: 23, verified: false }],
      dated_events: [{ date_label: '24 December 2026', context: 'Event happened.', url: 'https://example.com/a', host: 'example.com', verified: false }],
      key_entities: [{ name: 'Microsoft', count: 4 }],
      entity_profile: { label: 'Satya Nadella', description: 'CEO of Microsoft', qid: 'Q7426870', url: 'https://en.wikipedia.org/wiki/Satya_Nadella' }
    },
    scraped_sources: [
      { title: 'Article', url: 'javascript:alert(1)', publisher_host: 'example.com', source_type: 'ARTICLE_BODY', http_status: 200, word_count: 500, utf8_bytes: 3200, raw_capture_sha256: 'deadbeef', qualification_status: 'REJECTED', qualification_reasons: ['TASK_FILTER'], preview_excerpt: 'Raw body words here.' }
    ]
  }
});
if (!html.includes('ur-scrape-showcase')) throw new Error('missing section id');
if (html.includes('<script>')) throw new Error('XSS not escaped');
if (html.includes('javascript:')) throw new Error('unsafe URL leaked');
if (!html.includes('$72.4 billion') || !html.includes('Q7426870') || !html.includes('Raw body words here.')) throw new Error('missing showcase content');
console.log('SHOWCASE_NODE_OK');
"""
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "SHOWCASE_NODE_OK" in proc.stdout
