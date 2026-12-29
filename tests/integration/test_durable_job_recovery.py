"""Integration tests for crash-safe SQLite-backed durable claim job leasing and recovery."""

from __future__ import annotations

import time
from types import SimpleNamespace

from backend.db import database as db
from backend.workers import claim_worker


def test_interrupted_in_progress_claim_recovers_and_completes_after_restart(monkeypatch):
    # 1. Insert a fresh claim and simulate Worker-A acquiring a short lease and crashing mid-flight
    claim = db.insert_claim(
        claim_hash="crash_recovery_hash_001",
        claim_text="Central bank kept policy rate unchanged at 6.5 percent.",
        normalized_text="Central bank kept policy rate unchanged at 6.5 percent.",
    )
    cid = claim["id"]
    t0 = 1_700_000_000.0

    assert db.acquire_claim_lease(cid, "worker-crashed-pid-100", lease_ttl_seconds=30.0, now_epoch=t0) is True
    db.update_claim_status(cid, "in_progress")

    # While lease is still active (t0 + 10s), another worker MUST NOT steal it or recover it
    assert db.acquire_claim_lease(cid, "worker-live-pid-200", lease_ttl_seconds=30.0, now_epoch=t0 + 10.0) is False
    assert db.recover_stale_jobs(now_epoch=t0 + 10.0) == []
    assert db.get_claim_by_id(cid)["status"] == "in_progress"

    # 2. Simulate process restart after lease expiry (t0 + 60s): clear in-memory caches as on cold boot
    db._mem_claims.clear()
    db._mem_hash_index.clear()
    db._mem_evidence.clear()

    recovered = claim_worker.recover_stale_claim_jobs(now_epoch=t0 + 60.0, reprocess=False)
    assert recovered == [cid]
    assert db.get_claim_by_id(cid)["status"] == "pending"
    assert db.get_claim_lease(cid) is None

    # 3. New worker picks up the recovered claim idempotently and finishes it
    fake_research = SimpleNamespace(
        gather_evidence_structured=lambda claim_text, source_url=None: {
            "supporting_evidence": [
                {"text": "Official central bank release confirmed 6.5% policy rate.", "url": "https://rbi.org.in/pr/1"}
            ],
            "refuting_evidence": [],
        }
    )
    fake_investigator = SimpleNamespace(
        process=lambda claim_text, evidence_json: {
            "verdict": "True",
            "confidence": 0.94,
            "severity": "Low",
            "reasoning": "Confirmed by official central bank press release.",
        }
    )
    monkeypatch.setattr(claim_worker, "_research_agent", fake_research)
    monkeypatch.setattr(claim_worker, "_investigator_agent", fake_investigator)

    claim_worker._process_claim_sync(cid, worker_id="worker-restarted-pid-300", lease_ttl_seconds=60.0)

    final_row = db.get_claim_by_id(cid)
    assert final_row["status"] == "completed"
    assert final_row["verdict"] == "True"
    assert db.get_claim_lease(cid) is None  # Lease cleanly released upon completion

    # Re-running on an already completed claim is an idempotent no-op
    calls = []
    monkeypatch.setattr(
        claim_worker,
        "_research_agent",
        SimpleNamespace(gather_evidence_structured=lambda *a, **k: calls.append(1) or {}),
    )
    claim_worker._process_claim_sync(cid, worker_id="worker-duplicate-pid-400")
    assert calls == []
