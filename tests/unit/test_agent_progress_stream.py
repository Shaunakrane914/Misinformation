"""Offline stream contracts, truthful progress and retained scan admission."""

import asyncio
import json
import threading
import time
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend.api import agents, research_stream
from backend.application.research.progress import progress_observer, report_progress


ROUTES = [
    ("scout", "/api/scout/analyze", "analyze_stock_live", {"ticker": "Infosys"}),
    ("trending", "/api/trending/scan", "trending_scan", {"query": "Example"}),
    ("brandshield", "/api/brandshield/scan", "brandshield_scan", {"brand_name": "Example"}),
    ("personal", "/api/personal/scan", "personal_watch_scan", {"name": "Example"}),
]


def records(text):
    return [(block.splitlines()[0][7:], json.loads(block.split("data: ", 1)[1]))
            for block in text.strip().split("\n\n")]


@pytest.mark.parametrize("agent,path,handler,payload", ROUTES)
def test_all_four_routes_stream_observed_stages_without_changing_results(api_client, monkeypatch, agent, path, handler, payload):
    result = {"status": "INSUFFICIENT_EVIDENCE", "sources": [], "unified_report": None}

    async def fake_endpoint(request):
        assert request.model_dump(exclude_none=True).items() >= payload.items()

        def scan():
            assert research_stream.live_article_stream.get() is True
            report_progress(pipeline_pass="test-pass", pipeline_completed=3, pipeline_total=13, pipeline_step="Qualification")
            return dict(result)
        return await asyncio.to_thread(agents._run_bounded_scan, agent, scan)

    monkeypatch.setattr(agents, handler, fake_endpoint)
    response = api_client.post(path + "/stream", json=payload)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    schema = api_client.get("/openapi.json").json()
    assert "text/event-stream" in schema["paths"][path + "/stream"]["post"]["responses"]["200"]["content"]
    assert response.headers.get("content-encoding") != "gzip"
    assert "no-store" in response.headers["cache-control"]
    events = records(response.text)
    assert events[-1][0] == "result"
    assert events[-1][1]["result"] == result
    assert events[-1][1]["completed"] == 3
    assert len({data["analysis_id"] for _, data in events}) == 1
    assert [data["phase"] for _, data in events if "phase" in data] == ["accepted", "analysis", "report"]
    assert any(data.get("pipeline_completed") == 3 for _, data in events)


@pytest.mark.parametrize("agent,path,handler,payload", ROUTES)
def test_busy_and_invalid_requests_never_start_another_scan(api_client, monkeypatch, agent, path, handler, payload):
    called = []

    async def unexpected(request):
        called.append(True)
        return {}

    monkeypatch.setattr(agents, handler, unexpected)
    lock = agents._BoundedScanAdmission(1)
    monkeypatch.setitem(agents._scan_locks, agent, lock)
    lock.acquire()
    try:
        response = api_client.post(path + "/stream", json=payload)
        assert response.status_code == 429
        assert response.headers["retry-after"] == "3"
        assert called == []
    finally:
        lock.release()
    assert api_client.post(path + "/stream", json={"ticker": "x" * 100, "name": "x" * 300, "brand_name": "x" * 300, "query": []}).status_code == 422


def test_failed_stream_never_claims_complete_or_leaks_exception(api_client, monkeypatch):
    async def fail(request):
        raise RuntimeError("SUPER_SECRET_PROVIDER_COOKIE")
    monkeypatch.setattr(agents, "analyze_stock_live", fail)
    response = api_client.post("/api/scout/analyze/stream", json={"ticker": "Example"})
    assert "SUPER_SECRET" not in response.text
    assert records(response.text)[-1][0] == "error"
    assert all(event != "result" for event, _ in records(response.text))


@pytest.mark.parametrize("disconnect", [True, False])
def test_disconnect_or_deadline_does_not_unlock_running_worker(monkeypatch, disconnect):
    started, release = threading.Event(), threading.Event()
    lock = agents._BoundedScanAdmission(1)
    monkeypatch.setitem(agents._scan_locks, "scout", lock)
    monkeypatch.setattr(research_stream, "HEARTBEAT_SECONDS", 0.005)
    monkeypatch.setattr(research_stream, "STREAM_TIMEOUT_SECONDS", 1 if disconnect else 0.02)

    async def callback():
        def scan():
            started.set()
            assert release.wait(timeout=3)
            return {"sources": []}
        return await asyncio.to_thread(agents._run_bounded_scan, "scout", scan)

    async def exercise():
        stream = research_stream.analysis_stream("scout", callback, lock)
        try:
            # A heartbeat may precede executor admission under CPU contention.
            # Exercise cancellation of an actually running worker, not a queued
            # callback; retain the lock/429/cleanup assertions unchanged.
            assert await asyncio.to_thread(started.wait, 1)
            messages = []
            async for message in stream.body_iterator:
                messages.append(message)
                if disconnect and "event: heartbeat" in message:
                    break
            await stream.body_iterator.aclose()
            assert started.is_set() and lock.locked()
            if not disconnect:
                assert '"status": 504' in messages[-1]
            with pytest.raises(HTTPException) as error:
                research_stream.analysis_stream("scout", callback, lock)
            assert error.value.status_code == 429
        finally:
            release.set()
            await asyncio.gather(*tuple(research_stream._running))
        assert not lock.locked()
        assert progress_observer.get() is None
    asyncio.run(exercise())


def test_pipeline_observations_preserve_reviewed_research_serialization():
    from tests.unit.test_research_pipeline_golden import capture_scenario
    baseline = capture_scenario("relevant")
    observed = []
    token = progress_observer.set(observed.append)
    try:
        assert capture_scenario("relevant") == baseline
    finally:
        progress_observer.reset(token)
    assert [item["pipeline_completed"] for item in observed] == [value for n in range(13) for value in (n, n + 1)]
    assert len({item["pipeline_pass"] for item in observed}) == 1
    with patch("backend.application.research.progress.progress_observer") as observer:
        observer.get.return_value.side_effect = RuntimeError("observer unavailable")
        report_progress(phase="analysis")


def test_concurrent_agents_keep_progress_request_local():
    async def exercise():
        async def collect(agent):
            async def callback():
                def scan():
                    report_progress(pipeline_pass=agent, pipeline_completed=0, pipeline_total=13, pipeline_step="Planning")
                    time.sleep(0.01)
                    return {"agent": agent}
                return await asyncio.to_thread(agents._run_bounded_scan, agent, scan)
            response = research_stream.analysis_stream(agent, callback, agents._scan_locks[agent])
            messages = [message async for message in response.body_iterator]
            events = records("".join(messages))
            assert {data.get("pipeline_pass") for _, data in events if "pipeline_pass" in data} == {agent}
            return events[-1][1]["analysis_id"]
        ids = await asyncio.gather(collect("scout"), collect("brandshield"))
        assert len(set(ids)) == 2
        assert progress_observer.get() is None
    asyncio.run(exercise())


def test_immediate_result_cannot_overtake_scheduled_progress():
    async def exercise():
        async def immediate():
            report_progress(phase="analysis", completed=1, total=3)
            report_progress(phase="report", completed=2, total=3)
            return {"sources": []}
        response = research_stream.analysis_stream("scout", immediate, threading.Lock())
        events = records("".join([message async for message in response.body_iterator]))
        assert [event for event, _ in events] == ["progress", "progress", "progress", "result"]
        assert [data["phase"] for _, data in events[:-1]] == ["accepted", "analysis", "report"]
    asyncio.run(exercise())


def test_failed_pipeline_step_is_not_counted_as_completed(monkeypatch):
    from backend.application.research import pipeline
    from backend.services.research.research_budget import ResearchBudget
    from backend.services.research.research_models import ResearchRequest
    observed = []

    def fail(*args):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(pipeline.QueryPlanningStage, "run", fail)
    token = progress_observer.set(observed.append)
    try:
        with pytest.raises(RuntimeError):
            pipeline.ResearchPipeline(ResearchBudget()).run(ResearchRequest(target="Example", domain="financial"))
    finally:
        progress_observer.reset(token)
    assert [event["pipeline_completed"] for event in observed] == [0, 0]
    assert observed[-1]["pipeline_failed"] is True


def test_stream_compacts_duplicate_payloads_while_preserving_ui_data():
    big_body = "x" * 20_000
    showcase = {"funnel": {"total_words_extracted": 84996}, "scraped_sources": [{"title": "A"}]}
    socials = [{"platform": "youtube", "title": "V"}]
    raw_result = {
        "status": "OK",
        "sources": [{"title": "S", "content_depth": "DEEP_READ"}],
        "retrieval": {
            "channels": {"news": {"status": "HEALTHY"}},
            "raw_acquisition_pool": {"sources": [{"readable_text": big_body}] * 5},
            "discovery_funnel": {"rows": [big_body]},
            "acquisition_attempts": [{"raw": big_body}],
            "query_records": [{"q": big_body}],
        },
        "retrieval_trace": {"raw_acquisition_pool": {"sources": [{"readable_text": big_body}] * 5}},
        "deep_research_trace": {"raw_acquisition_pool": {"sources": [{"readable_text": big_body}] * 5}},
        "research_corpus": {
            "funnel": {"candidates_found": 2},
            "raw_acquisition_pool": {"sources": [{"readable_text": big_body}] * 5},
            "raw_candidates": [{"id": "c1", "title": "C1", "url": "https://a.test", "content": big_body, "metadata": {"transport": big_body}}],
            "ranked_candidates": [{"id": "c1", "title": "C1", "url": "https://a.test", "content": big_body, "metadata": {"transport": big_body}}],
            "deep_read_sources": [{"id": "c1", "title": "C1", "url": "https://a.test", "content": big_body, "snippet": "short"}],
            "findings": [{"id": "f1"}],
        },
        "evidence": [{"id": "e1", "title": "E1", "snippet": "kept snippet", "content": big_body, "metadata": {"honest_disclosure": "ok"}}],
        "scrape_showcase": showcase,
        "social_signals": socials,
        "unified_report": {
            "scrape_showcase": showcase,
            "social_signals": socials,
            "evidence": [{"id": "e1", "title": "E1"}],
        },
    }
    compacted = research_stream._compact_stream_result(raw_result)
    assert "retrieval_trace" not in compacted
    assert "deep_research_trace" not in compacted
    assert "scrape_showcase" not in compacted
    assert "social_signals" not in compacted
    assert compacted["unified_report"]["scrape_showcase"] == showcase
    assert compacted["unified_report"]["social_signals"] == socials
    assert compacted["retrieval"]["channels"] == {"news": {"status": "HEALTHY"}}
    assert "raw_acquisition_pool" not in compacted["retrieval"]
    assert "raw_acquisition_pool" not in compacted["research_corpus"]
    assert compacted["research_corpus"]["funnel"] == {"candidates_found": 2}
    assert compacted["research_corpus"]["findings"] == [{"id": "f1"}]
    assert len(compacted["research_corpus"]["raw_candidates"]) == 1
    assert len(compacted["research_corpus"]["deep_read_sources"]) == 1
    assert compacted["evidence"][0]["snippet"] == "kept snippet"
    assert compacted["evidence"][0]["metadata"]["honest_disclosure"] == "ok"
    assert len(json.dumps(compacted)) < 10_000
    # Original dict is never mutated (non-stream REST & SQLite history stay intact).
    assert "retrieval_trace" in raw_result
    assert len(raw_result["evidence"][0]["content"]) == 20_000


def test_live_stream_keeps_heartbeats_until_a_slow_article_and_report(monkeypatch):
    assert research_stream.STREAM_TIMEOUT_SECONDS is None
    monkeypatch.setattr(research_stream, "HEARTBEAT_SECONDS", 0.005)

    async def exercise():
        async def worker():
            report_progress(phase="harvesting", fetched_articles=[{"url": "https://example.org/first"}])
            await asyncio.sleep(0.04)
            report_progress(phase="harvesting", fetched_articles=[{"url": "https://example.org/first"},
                                                                 {"url": "https://example.org/slow"}])
            return {"status": "COMPLETED"}

        stream = research_stream.analysis_stream("trending", worker, threading.Lock())
        events = records("".join([message async for message in stream.body_iterator]))
        assert any(kind == "heartbeat" for kind, _ in events)
        assert [len(data["fetched_articles"]) for _, data in events if "fetched_articles" in data] == [1, 2]
        assert events[-1][0] == "result"
        assert not research_stream.live_article_stream.get()
    asyncio.run(exercise())
