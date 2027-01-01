"""Ephemeral live observation, not a persistent/resumable job queue.

Disconnects/deadlines stop observation, NOT blocking provider threads. Normal
per-agent admission stays held until its actual worker finishes.
"""

import asyncio
import json
import logging
import os
import time
import uuid

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from starlette.responses import StreamingResponse

from backend.application.research.progress import live_article_stream, progress_observer

logger = logging.getLogger(__name__)
STREAM_TIMEOUT_SECONDS = None  # By default observe until completion or disconnect.
HEARTBEAT_SECONDS = 5
_running = set()


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


_DROP_RETRIEVAL_KEYS = ("raw_acquisition_pool", "discovery_funnel", "acquisition_attempts", "query_records")
_CORPUS_ITEM_KEEP_KEYS = (
    "id", "evidence_id", "title", "url", "canonical_url", "publisher_host",
    "platform", "channel", "source_role", "content_depth", "published_at",
    "published", "relevance_score", "word_count", "quality_tensor", "primary_source",
)
_CORPUS_META_KEEP_KEYS = ("honest_disclosure", "content_depth", "source_role", "published_at", "source_type")


def _slim_corpus_item(item):
    if not isinstance(item, dict):
        return item
    slim = {key: item[key] for key in _CORPUS_ITEM_KEEP_KEYS if key in item}
    snippet = item.get("snippet")
    if isinstance(snippet, str):
        slim["snippet"] = snippet[:600]
    elif isinstance(item.get("content"), str) and item["content"]:
        slim["snippet"] = item["content"][:600]
    meta = item.get("metadata")
    if isinstance(meta, dict):
        kept = {key: meta[key] for key in _CORPUS_META_KEEP_KEYS if key in meta}
        if kept:
            slim["metadata"] = kept
    return slim


def _compact_stream_result(result):
    """Strip duplicate internal trace/pool copies from SSE wire payloads only.

    Non-stream REST endpoints and SQLite saved reports retain the full result.
    All frontend-rendered fields (including unified_report, scrape_showcase,
    social_signals, retrieval.channels, and ForensicExplorer counts) stay intact.
    """
    if not isinstance(result, dict):
        return result
    out = dict(result)
    out.pop("retrieval_trace", None)
    out.pop("deep_research_trace", None)

    retrieval = out.get("retrieval")
    if isinstance(retrieval, dict):
        out["retrieval"] = {k: v for k, v in retrieval.items() if k not in _DROP_RETRIEVAL_KEYS}

    preserve_raw_pool = os.getenv("AEGIS_STREAM_PRESERVE_RAW_POOL", "").strip().lower() in {"1", "true", "yes"}
    corpus = out.get("research_corpus")
    if isinstance(corpus, dict):
        compact_corpus = {
            k: v for k, v in corpus.items()
            if preserve_raw_pool or k != "raw_acquisition_pool"
        }
        for list_key in ("raw_candidates", "ranked_candidates", "deep_read_sources"):
            rows = compact_corpus.get(list_key)
            if isinstance(rows, list):
                compact_corpus[list_key] = [_slim_corpus_item(row) for row in rows]
        out["research_corpus"] = compact_corpus

    ur = out.get("unified_report")
    if isinstance(ur, dict):
        if ur.get("scrape_showcase") is not None:
            out.pop("scrape_showcase", None)
        if ur.get("social_signals") is not None:
            out.pop("social_signals", None)

    evidence = out.get("evidence")
    if isinstance(evidence, list):
        compact_evidence = []
        for item in evidence:
            if isinstance(item, dict) and isinstance(item.get("content"), str) and len(item["content"]) > 1200:
                copy_item = dict(item)
                copy_item["content"] = item["content"][:1200]
                compact_evidence.append(copy_item)
            else:
                compact_evidence.append(item)
        out["evidence"] = compact_evidence
    return out


def analysis_stream(agent, callback, admission_lock):
    # Fast precheck; _run_bounded_scan remains the atomic admission owner.
    if admission_lock.locked():
        raise HTTPException(429, "Agent is handling another scan; retry shortly", headers={"Retry-After": "3"})
    analysis_id = str(uuid.uuid4())
    loop = asyncio.get_running_loop()
    started = time.monotonic()
    queue = asyncio.Queue(maxsize=64)
    observing = True

    def enqueue(event, data):
        if not observing:
            return
        if queue.full():
            queue.get_nowait()
        queue.put_nowait((event, data))

    def observe(data):
        event = {**data, "analysis_id": analysis_id,
                 "elapsed_seconds": round(time.monotonic() - started, 2)}
        try:
            loop.call_soon_threadsafe(enqueue, "progress", event)
        except RuntimeError:
            pass

    async def run():
        from backend.services.research.article_library import Library, current
        library_token = current.set(Library())
        token = progress_observer.set(observe)
        live_token = live_article_stream.set(True)
        try:
            observe({"phase": "accepted", "completed": 0, "total": 3})
            logger.info("[Analysis] id=%s agent=%s started", analysis_id, agent)
            result = _compact_stream_result(jsonable_encoder(await callback()))
            json.dumps(result, allow_nan=False, separators=(",", ":"))  # Fail inside the guarded task, not mid-stream.
            # Use the SAME FIFO bridge as worker progress. Direct enqueue here
            # can overtake call_soon_threadsafe callbacks on a fast completion.
            loop.call_soon_threadsafe(enqueue, "result", {"analysis_id": analysis_id, "completed": 3, "total": 3, "result": result})
            logger.info("[Analysis] id=%s agent=%s completed elapsed_s=%.2f", analysis_id, agent, time.monotonic() - started)
        except Exception as error:
            code = error.status_code if isinstance(error, HTTPException) else 500
            loop.call_soon_threadsafe(enqueue, "error", {"analysis_id": analysis_id, "status": code,
                                                       "message": "Agent is busy; wait before retrying." if code == 429 else "Research failed; no completed result is claimed."})
            logger.warning("[Analysis] id=%s agent=%s failed type=%s status=%s", analysis_id, agent, type(error).__name__, code)
        finally:
            current.reset(library_token)
            live_article_stream.reset(live_token)
            progress_observer.reset(token)

    # Retain job on client disconnect: cancelling to_thread would release the
    # observer but not stop the actual mutable worker. No unsafe early unlock.
    task = asyncio.create_task(run())
    _running.add(task)
    task.add_done_callback(_running.discard)

    async def events():
        nonlocal observing
        try:
            while True:
                remaining = (float("inf") if STREAM_TIMEOUT_SECONDS is None
                             else STREAM_TIMEOUT_SECONDS - (time.monotonic() - started))
                if remaining <= 0:
                    yield encode("error", {"analysis_id": analysis_id, "status": 504,
                                          "message": "Observation deadline reached. Server work may still continue; do not repeatedly retry."})
                    break
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=min(HEARTBEAT_SECONDS, remaining))
                except asyncio.TimeoutError:
                    event, data = "heartbeat", {"analysis_id": analysis_id,
                                               "elapsed_seconds": round(time.monotonic() - started, 2)}
                yield encode(event, data)
                if event in {"result", "error"}:
                    break
        finally:
            observing = False

    return EventStreamResponse(events(), headers={
        "Cache-Control": "no-cache, no-store, no-transform", "X-Accel-Buffering": "no",
        "X-Analysis-ID": analysis_id,
    })


def encode(event, data):
    sep = (",", ":") if event == "result" else None
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True, separators=sep)}\n\n"
