"""Reattach by an unguessable ID. Cancellation also requires the client key."""
import asyncio
import json
import logging
import threading
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, UUID4, ValidationError

from backend.api import agents
from backend.application.research.progress import live_article_stream, progress_observer
from backend.services import research_queue as queue
from backend.services.investigation_history import get_report
from backend.services.research.article_library import Library, current

router = APIRouter(prefix="/api/research/jobs", tags=["Research"])
log = logging.getLogger(__name__)
AGENTS = {
    "scout": (agents.ScoutAnalyzeRequest, agents.analyze_stock_live),
    "trending": (agents.TrendingScanRequest, agents.trending_scan),
    "brandshield": (agents.BrandShieldScanRequest, agents.brandshield_scan),
    "personal": (agents.PersonalScanRequest, agents.personal_watch_scan),
}


class Key(BaseModel):
    key: UUID4


class Submission(Key):
    agent: str
    payload: dict


@router.post("", status_code=202)
def submit(body: Submission):
    if body.agent not in AGENTS or len(json.dumps(body.payload)) > 8192 or body.payload.get("phone_number"):
        raise HTTPException(422, "Expected a public research query")
    try:
        request = AGENTS[body.agent][0](**body.payload)
        uid = queue.submit(body.agent, jsonable_encoder(request, exclude_none=True), body.key)
    except ValidationError:
        raise HTTPException(422, "Invalid research fields") from None
    except ValueError:
        raise HTTPException(409, "Request key already used") from None
    except OverflowError:
        raise HTTPException(429, "Research queue full", headers={"Retry-After": "30"}) from None
    return {"id": uid}


@router.get("/{uid}")
def status(uid: UUID, response: Response, after: int = 0):
    response.headers["Cache-Control"] = "private, no-store"
    data = queue.read(str(uid), after)
    if not data:
        raise HTTPException(404, "Unknown investigation")
    if data["state"] == "complete" and not (data["result"] or {}).get("unified_report"):
        report = get_report(str(uid))
        if not report:
            raise HTTPException(503, "Stored report unavailable")
        data["result"] = {**(data["result"] or {}), "unified_report": report, "investigation_id": str(uid)}
    return data


@router.post("/{uid}/cancel")
def cancel(uid: UUID, body: Key):
    if not queue.cancel(str(uid), body.key):
        raise HTTPException(409, "No matching active investigation")
    return {"state": "cancelled"}


async def process(job):
    uid, owner, agent, payload = job
    stopped = threading.Event()
    model, callback = AGENTS[agent]
    if await asyncio.to_thread(get_report, uid):
        await asyncio.to_thread(queue.update, uid, owner, state="complete")
        return
    previous = await asyncio.to_thread(queue.read, uid)
    progress = {}

    def checkpoint(card):
        if not queue.update(uid, owner, card=card):
            stopped.set()

    def observe(data):
        progress.update({k: v for k, v in data.items() if k in {
            "phase", "stage", "completed", "total", "queries_generated", "candidate_urls",
            "reads_attempted", "failed_reads", "article_bodies", "unread_candidates", "unread_reasons",
            "pipeline_step", "pipeline_completed", "pipeline_total"}})

    async def heartbeat():
        while True:
            await asyncio.sleep(2)
            if not await asyncio.to_thread(queue.update, uid, owner, progress=progress.copy()):
                stopped.set()
                return

    library = Library(previous["articles"], checkpoint, stopped.is_set, uid)
    tokens = [(current, current.set(library)), (live_article_stream, live_article_stream.set(True)),
              (progress_observer, progress_observer.set(observe))]
    pulse = asyncio.create_task(heartbeat())
    try:
        result = await callback(model(**payload))
        # Preserve agent-specific result fields for specialist dashboards.
        from backend.api.research_stream import _compact_stream_result
        compact = _compact_stream_result(jsonable_encoder(result))
        if not isinstance(compact, dict) or not compact.get("unified_report"):
            raise ValueError("Missing report")
        if not await asyncio.to_thread(get_report, uid):
            raise ValueError("Report persistence failed")
        await asyncio.to_thread(queue.update, uid, owner, state="complete", progress=progress.copy(), result=compact)
    except Exception as error:
        if getattr(error, "status_code", None) == 429:
            await asyncio.to_thread(queue.update, uid, owner, state="queued")
        else:
            log.warning("Investigation %s failed (%s)", uid, type(error).__name__)
            await asyncio.to_thread(queue.update, uid, owner, state="failed",
                                    reason="Research stopped. Collected articles remain available.")
    finally:
        stopped.set()
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)
        for var, value in tokens:
            var.reset(value)


async def worker():
    while True:
        try:
            job = await asyncio.to_thread(queue.claim)
            if job:
                await process(job)
                continue
        except Exception as error:
            log.warning("Research queue unavailable (%s)", type(error).__name__)
            await asyncio.sleep(10)
        await asyncio.sleep(2)
