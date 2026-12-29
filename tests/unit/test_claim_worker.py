"""Wave 2 TDD regressions for backend/workers/claim_worker.py (AEGIS-P0-010)."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.workers import claim_worker


def test_claim_worker_offloads_blocking_work_off_event_loop(monkeypatch):
    """process_claim must NOT block the asyncio event loop while research/investigation runs."""
    event_loop_tid = threading.get_ident()
    worker_tids = []
    heartbeat_ran_during_work = []
    work_finished = []

    def fake_get_claim(cid):
        return {"id": cid, "claim_text": "Blocking check claim", "normalized_text": "Blocking check claim", "source_url": None}

    def fake_gather(claim_text, source_url=None):
        worker_tids.append(threading.get_ident())
        time.sleep(0.08)
        work_finished.append(True)
        return {
            "supporting_evidence": [{"text": "Verified report", "url": "https://reuters.com/test"}],
            "refuting_evidence": [],
        }

    def fake_investigate(claim_text, evidence_json):
        worker_tids.append(threading.get_ident())
        return {
            "verdict": "True",
            "confidence": 0.8,
            "severity": "Low",
            "reasoning": "Supported by verified report.",
        }

    inserted_evidence = []
    final_results = []

    monkeypatch.setattr(claim_worker, "get_claim_by_id", fake_get_claim)
    monkeypatch.setattr(claim_worker, "update_claim_status", lambda cid, st: True)
    monkeypatch.setattr(claim_worker, "save_claim_research", lambda cid, c: True)
    monkeypatch.setattr(
        claim_worker,
        "insert_evidence",
        lambda claim_id, source_url, summary, stance: inserted_evidence.append((claim_id, source_url, summary, stance)),
    )
    monkeypatch.setattr(
        claim_worker,
        "update_claim_final_result",
        lambda **kwargs: final_results.append(kwargs),
    )
    monkeypatch.setattr(
        claim_worker,
        "_research_agent",
        SimpleNamespace(gather_evidence_structured=fake_gather, process=fake_gather),
    )
    monkeypatch.setattr(
        claim_worker,
        "_investigator_agent",
        SimpleNamespace(process=fake_investigate, investigate=fake_investigate, extract_verdict=lambda x: x),
    )

    async def run():
        async def beat():
            await asyncio.sleep(0.01)
            heartbeat_ran_during_work.append(not work_finished)

        await asyncio.gather(claim_worker.process_claim("claim-async-1"), beat())

    asyncio.run(run())

    assert heartbeat_ran_during_work == [True], "process_claim blocked the asyncio event loop!"
    assert all(tid != event_loop_tid for tid in worker_tids), "Sync work executed on event loop thread"
    assert len(inserted_evidence) == 1, "Dict evidence entries must be persisted, not dropped"
    assert inserted_evidence[0][1] == "https://reuters.com/test"
    assert final_results and final_results[0]["verdict"] == "True"


def test_claim_worker_handles_failure_cleanly_in_sqlite_mode_without_supabase(monkeypatch):
    """When db.supabase is None and an exception happens, claim_worker must not crash with AttributeError."""
    from backend.db import database as db

    statuses = []
    verdicts = []

    monkeypatch.setattr(db, "supabase", None)
    monkeypatch.setattr(claim_worker, "get_claim_by_id", lambda cid: {"id": cid, "claim_text": "Boom claim"})
    monkeypatch.setattr(claim_worker, "update_claim_status", lambda cid, st: statuses.append((cid, st)))
    monkeypatch.setattr(
        claim_worker,
        "update_claim_final_result",
        lambda **kwargs: verdicts.append(kwargs),
    )

    def exploding_gather(*args, **kwargs):
        raise RuntimeError("sensitive_internal_secret_12345")

    monkeypatch.setattr(
        claim_worker,
        "_research_agent",
        SimpleNamespace(gather_evidence_structured=exploding_gather, process=exploding_gather),
    )

    # Must complete without raising AttributeError: 'NoneType' object has no attribute 'table'
    asyncio.run(claim_worker.process_claim("claim-err-1"))

    assert ("claim-err-1", "failed") in statuses
    # Sanitized failure reasoning persisted via safe DB helper without leaking secret
    if verdicts:
        assert "sensitive_internal_secret_12345" not in str(verdicts[-1].get("reasoning", ""))
