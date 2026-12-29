"""
Claim Worker

Asynchronous claim processing logic for the misinformation detection system.
Offloads synchronous research, investigation, and database work off the asyncio
event loop using bounded concurrency, and persists failures safely in both
SQLite and Supabase modes.
"""

from __future__ import annotations

import asyncio
import logging
import os
import traceback
from typing import Any, Dict, List, Optional

from backend.agents.research_agent import ResearchAgent
from backend.agents.investigator_agent import InvestigatorAgent
from backend.db.database import (
    acquire_claim_lease,
    get_claim_by_id,
    insert_evidence,
    recover_stale_jobs,
    release_claim_lease,
    save_claim_research,
    update_claim_final_result,
    update_claim_status,
)
import socket
import uuid

logger = logging.getLogger(__name__)

_research_agent = None
_investigator_agent = None
_MAX_WORKER_CONCURRENCY = max(1, int(os.getenv("AEGIS_CLAIM_WORKER_CONCURRENCY", "4")))
_DEFAULT_LEASE_TTL_SECONDS = max(10.0, float(os.getenv("AEGIS_CLAIM_LEASE_TTL_SECONDS", "120")))
_WORKER_INSTANCE_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
_worker_semaphore: Optional[asyncio.Semaphore] = None


def _get_worker_semaphore() -> asyncio.Semaphore:
    global _worker_semaphore
    if _worker_semaphore is None:
        _worker_semaphore = asyncio.Semaphore(_MAX_WORKER_CONCURRENCY)
    return _worker_semaphore


def _extract_evidence_entry(item: Any, stance: str, fallback_url: Optional[str]) -> Optional[Dict[str, Any]]:
    """Normalize both structured dict evidence entries and legacy strings."""
    if isinstance(item, dict):
        summary = (
            item.get("text")
            or item.get("quote")
            or item.get("summary")
            or item.get("snippet")
            or item.get("title")
            or ""
        )
        summary = str(summary).strip()
        if not summary:
            return None
        return {
            "summary": summary,
            "stance": stance,
            "source_url": item.get("url") or item.get("canonical_url") or fallback_url,
        }
    if isinstance(item, str) and item.strip():
        return {
            "summary": item.strip(),
            "stance": stance,
            "source_url": fallback_url,
        }
    return None


def _process_claim_sync(
    claim_id: str,
    *,
    worker_id: Optional[str] = None,
    lease_ttl_seconds: Optional[float] = None,
) -> None:
    """Synchronous claim pipeline executed inside a worker thread with durable SQLite leasing."""
    active_worker = worker_id or _WORKER_INSTANCE_ID
    ttl = _DEFAULT_LEASE_TTL_SECONDS if lease_ttl_seconds is None else float(lease_ttl_seconds)
    logger.info(f"[ClaimWorker] [{claim_id}] Starting claim processing (worker={active_worker})")

    if not acquire_claim_lease(claim_id, active_worker, lease_ttl_seconds=ttl):
        logger.info(f"[ClaimWorker] [{claim_id}] Active lease held by another worker; skipping duplicate execution")
        return

    try:
        claim = get_claim_by_id(claim_id)
        if not claim:
            logger.error(f"[ClaimWorker] [{claim_id}] Claim not found in database")
            return
        if claim.get("status") == "completed":
            logger.info(f"[ClaimWorker] [{claim_id}] Claim already completed; idempotent no-op")
            return

        claim_text = claim.get("normalized_text") or claim.get("claim_text") or ""
        logger.info(f"[ClaimWorker] [{claim_id}] Claim text: {claim_text[:100]}...")

        update_claim_status(claim_id, "in_progress")

        global _research_agent, _investigator_agent
        if _research_agent is None:
            _research_agent = ResearchAgent()
        if _investigator_agent is None:
            _investigator_agent = InvestigatorAgent()

        source_url = claim.get("source_url")
        logger.info(f"[ClaimWorker] [{claim_id}] Running ResearchAgent (source_url={source_url})")
        try:
            evidence_json = _research_agent.gather_evidence_structured(claim_text, source_url=source_url)
        except Exception as e_ev:
            logger.warning(f"[ClaimWorker] [{claim_id}] gather_evidence_structured failed, falling back to process(): {e_ev}")
            evidence_json = _research_agent.process(claim_text, source_url=source_url)

        if not isinstance(evidence_json, dict):
            evidence_json = {"supporting_evidence": [], "refuting_evidence": []}

        corpus_data = evidence_json.get("research_corpus")
        if corpus_data:
            save_claim_research(claim_id, corpus_data)

        logger.info(f"[ClaimWorker] [{claim_id}] Running InvestigatorAgent.process()")
        try:
            verdict_json = _investigator_agent.process(claim_text, evidence_json)
            if isinstance(verdict_json, str):
                verdict_json = _investigator_agent.extract_verdict(verdict_json)
        except Exception as e_inv:
            logger.warning(f"[ClaimWorker] [{claim_id}] process failed, falling back to investigate(): {e_inv}")
            try:
                verdict_json = _investigator_agent.investigate(claim_text, evidence_json)
                if isinstance(verdict_json, str):
                    verdict_json = _investigator_agent.extract_verdict(verdict_json)
            except Exception:
                verdict_json = {
                    "verdict": "Unverified",
                    "confidence": None,
                    "severity": "Low",
                    "reasoning": "Investigation incomplete due to downstream processing error.",
                }

        if isinstance(verdict_json, str):
            verdict_json = _investigator_agent.extract_verdict(verdict_json)
        if not isinstance(verdict_json, dict):
            verdict_json = {
                "verdict": "Unverified",
                "confidence": None,
                "severity": "Low",
                "reasoning": "Investigation incomplete due to invalid verdict output.",
            }

        evidence_items_to_insert: List[Dict[str, Any]] = []
        seen_summaries: set[str] = set()

        for ev in evidence_json.get("supporting_evidence", []) or []:
            entry = _extract_evidence_entry(ev, "supporting", source_url)
            if entry and entry["summary"] not in seen_summaries:
                seen_summaries.add(entry["summary"])
                evidence_items_to_insert.append(entry)

        for ev in evidence_json.get("refuting_evidence", []) or []:
            entry = _extract_evidence_entry(ev, "refuting", source_url)
            if entry and entry["summary"] not in seen_summaries:
                seen_summaries.add(entry["summary"])
                evidence_items_to_insert.append(entry)

        investigated = evidence_json.get("investigated_sources") or evidence_json.get("evidence") or []
        for inv in investigated:
            if isinstance(inv, dict) and inv.get("url"):
                summary_text = (inv.get("snippet") or inv.get("title") or (inv.get("content") or "")[:200]).strip()
                if summary_text and summary_text not in seen_summaries:
                    seen_summaries.add(summary_text)
                    evidence_items_to_insert.append({
                        "summary": summary_text,
                        "stance": "supporting" if inv.get("support_score", 0.5) >= 0.5 else "refuting",
                        "source_url": inv.get("url"),
                    })

        logger.info(f"[ClaimWorker] [{claim_id}] Inserting {len(evidence_items_to_insert)} evidence items")
        for ev_item in evidence_items_to_insert:
            try:
                insert_evidence(
                    claim_id=claim_id,
                    source_url=ev_item.get("source_url"),
                    summary=ev_item["summary"],
                    stance=ev_item["stance"],
                )
            except Exception as ev_err:
                logger.warning(f"[ClaimWorker] [{claim_id}] Error inserting evidence item: {ev_err}")

        update_claim_final_result(
            claim_id=claim_id,
            verdict=verdict_json.get("verdict"),
            confidence=verdict_json.get("confidence"),
            severity=verdict_json.get("severity"),
            reasoning=verdict_json.get("reasoning"),
        )
        logger.info(
            f"[ClaimWorker] [{claim_id}] Completed: verdict={verdict_json.get('verdict')} "
            f"(confidence={verdict_json.get('confidence')}, severity={verdict_json.get('severity')})"
        )

    except Exception as e:
        logger.error(f"[ClaimWorker] [{claim_id}] PROCESSING FAILED: {type(e).__name__}: {e}")
        logger.error(traceback.format_exc())

        try:
            update_claim_final_result(
                claim_id=claim_id,
                verdict="Insufficient Evidence",
                confidence=None,
                severity="Low",
                reasoning="Internal processing error occurred while evaluating this claim.",
            )
            update_claim_status(claim_id, "failed")
            logger.info(f"[ClaimWorker] [{claim_id}] Error status persisted cleanly")
        except Exception as db_error:
            logger.error(f"[ClaimWorker] [{claim_id}] Failed to update error status: {db_error}")
    finally:
        release_claim_lease(claim_id, active_worker)


def recover_stale_claim_jobs(*, now_epoch: Optional[float] = None, reprocess: bool = False) -> List[str]:
    """Recover stale `in_progress` claim jobs whose leases expired (e.g. after crash/restart)."""
    recovered = recover_stale_jobs(now_epoch=now_epoch)
    if reprocess:
        for cid in recovered:
            _process_claim_sync(cid)
    return recovered


async def process_claim(claim_id: str) -> None:
    """Process a claim without blocking the FastAPI asyncio event loop."""
    sem = _get_worker_semaphore()
    async with sem:
        await asyncio.to_thread(_process_claim_sync, claim_id)
