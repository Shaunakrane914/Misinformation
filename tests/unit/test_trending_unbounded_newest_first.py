"""TDD tests for unbounded newest-first Trending mode and article body/date recovery."""
from datetime import datetime, timezone
from bs4 import BeautifulSoup

from backend.infrastructure.acquisition.adapters.web.page_extraction import (
    extract_observed_page_details,
    extract_readable_page,
    observe_anchored_article_body,
)
from backend.services.report_builder import ReportBuilder
from backend.services.research.harvesting import diversified_queries
from backend.services.research.relevance_gate import RelevanceGate
from backend.services.research.research_models import EvidenceItem
from backend.services.research.temporal_guard import (
    TemporalGuard,
    explicit_trending_window,
    requested_trending_window,
)


REF = datetime(2026, 12, 25, 13, 30, tzinfo=timezone.utc)


def test_explicit_trending_window_distinguishes_explicit_vs_unspecified():
    assert explicit_trending_window("Deepika Padukone") is None
    assert explicit_trending_window("Deepika Padukone last 48 hours") == 48.0
    assert explicit_trending_window("Deepika Padukone past 7 days") == 168.0
    assert requested_trending_window("Deepika Padukone") == 48.0


def test_unbounded_temporal_guard_keeps_dated_and_undated_orders_newest_first_rejects_future():
    guard = TemporalGuard()
    recent_9d = guard.evaluate(
        {"title": "Deepika Padukone March 2027 return", "published_at": "2026-12-16T17:10:00Z"},
        reference_time=REF,
        window_hours=0.0,
    )
    older_5m = guard.evaluate(
        {"title": "Deepika Padukone third trimester", "published_at": "2026-07-11T02:21:36Z"},
        reference_time=REF,
        window_hours=0.0,
    )
    undated = guard.evaluate(
        {"title": "Deepika Padukone report without meta date", "published_at": ""},
        reference_time=REF,
        window_hours=0.0,
    )
    future = guard.evaluate(
        {"title": "Bogus future article", "published_at": "2027-01-10T00:00:00Z"},
        reference_time=REF,
        window_hours=0.0,
    )
    assert recent_9d.is_eligible is True
    assert older_5m.is_eligible is True
    assert undated.is_eligible is True and undated.status == "UNDATED"
    assert future.is_eligible is False and future.status == "FUTURE_DATED"
    assert recent_9d.recency_score > older_5m.recency_score > undated.recency_score


def test_unbounded_relevance_gate_accepts_older_relevant_articles_while_strict_48h_rejects():
    item = EvidenceItem(
        id="mc-1",
        canonical_url="https://www.moneycontrol.com/entertainment/deepika-padukone-march-2027.html",
        title="Deepika Padukone to resume work in March 2027",
        content=(
            "Deepika Padukone is reportedly planning to return to film and ad shoots in March 2027, "
            "six months after welcoming her second daughter with Ranveer Singh."
        ),
        published_at="2026-12-16T17:10:00Z",
        metadata={"read_success": True, "layer2_eligible": True},
    )
    gate = RelevanceGate(reference_time=REF)
    strict = gate.evaluate_item(item, "Deepika Padukone", domain="trending", window_hours=48.0)
    unbounded = gate.evaluate_item(item, "Deepika Padukone", domain="trending", window_hours=0.0)
    assert strict.is_accepted is False and strict.temporal_status == "STALE"
    assert unbounded.is_accepted is True


def test_diversified_queries_omits_when_2d_when_unbounded():
    unbounded = diversified_queries("Deepika Padukone", domain="trending", window_hours=0.0)
    strict = diversified_queries("Deepika Padukone", domain="trending", window_hours=48.0)
    assert unbounded and all("when:2d" not in row["query_text"] and "after:" not in row["query_text"] for row in unbounded)
    assert strict and all("when:2d" in row["query_text"] for row in strict)


def test_report_builder_unbounded_mode_never_claims_48_hour_window():
    report = ReportBuilder.from_trending_result(
        query="Deepika Padukone",
        trend_data={
            "evidence": [],
            "retrieval_trace": {
                "trending_window_hours": 0.0,
                "acquisition_metrics": {"successful_captures": 0, "article_bodies": 0, "failed_reads_by_cause": {}},
            },
        },
    )
    assert "48-hour" not in report.summary
    assert "48-hour" not in (report.processing_notes.get("task_answer") or {}).get("summary", "")


def test_extract_readable_page_strips_site_header_chrome_and_recovers_editorial_byline():
    html = """
    <html><head><title>Deepika Padukone to resume work in March 2027</title></head>
    <body>
      <header class="site-header">
        <a href="/en">English</a> <a href="/hi">Hindi</a> <a href="/login">Login</a>
        <a href="/loans">Loans up to 50 Lakhs</a> <a href="/pro">Go PRO</a>
      </header>
      <div class="wrapper">
        <h1>Deepika Padukone to resume work in March 2027</h1>
        <p class="byline">Entertainment desk December 16, 2026 / 22:40 IST</p>
        <p>Deepika Padukone is reportedly planning to return to work in March 2027, six months after welcoming her second daughter with Ranveer Singh.</p>
        <p>The actress welcomed their baby girl on September 19, 2026 and later announced the name Devi Padukone Singh in a joint social media post.</p>
        <p>According to industry reports, several consumer brands in India and abroad are waiting for Deepika Padukone to begin her upcoming advertising campaigns.</p>
        <p>On the work front, Deepika Padukone has two upcoming film projects titled Raaka and King alongside Shah Rukh Khan.</p>
      </div>
    </body></html>
    """
    soup = BeautifulSoup(html, "lxml")
    extracted = extract_readable_page(soup)
    details = extract_observed_page_details(soup, "https://www.moneycontrol.com/entertainment/deepika-padukone.html")
    assert "Loans up to 50 Lakhs" not in extracted["text"]
    page = {**details, **extracted, "title": "Deepika Padukone to resume work in March 2027"}
    recovery = observe_anchored_article_body(extracted["text"], page)
    assert recovery is not None and len(recovery["spans"]) >= 3
