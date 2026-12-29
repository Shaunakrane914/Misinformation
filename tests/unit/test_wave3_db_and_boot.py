"""Wave 3 TDD regressions: SQLite integrity, WAL, indexes, zero-boot-preload,
honest write-failure reporting, UUID FK integrity in claims.py, and SQL schema alignment."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_sqlite_enables_wal_fk_indexes_and_user_version(tmp_path, monkeypatch):
    from backend.db import database as db

    db_file = tmp_path / "wal_test.db"
    monkeypatch.setattr(db, "SQLITE_DB_PATH", str(db_file))
    monkeypatch.setattr(db, "supabase", None)
    db._init_sqlite_db()

    with sqlite3.connect(str(db_file)) as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        indexes = {
            row[1]
            for row in conn.execute("SELECT type, name FROM sqlite_master WHERE type='index'").fetchall()
        }

    assert journal_mode == "wal", f"Expected WAL journal_mode, got {journal_mode}"
    assert user_version >= 1, "SQLite schema must record PRAGMA user_version >= 1"
    assert "idx_claims_created_at" in indexes
    assert "idx_claims_status" in indexes
    assert "idx_evidence_claim_id" in indexes


def test_init_sqlite_does_not_preload_all_rows_into_ram(tmp_path, monkeypatch):
    from backend.db import database as db

    db_file = tmp_path / "no_preload.db"
    monkeypatch.setattr(db, "SQLITE_DB_PATH", str(db_file))
    monkeypatch.setattr(db, "supabase", None)
    db._mem_claims.clear()
    db._mem_hash_index.clear()
    db._mem_evidence.clear()
    db._mem_research.clear()
    db._init_sqlite_db()

    row = db.insert_claim("hash_np_1", "Claim text one", "claim text one")
    db.save_claim_research(row["id"], {"funnel": {"deep_reads_count": 2}, "blob": "x" * 4096})

    # Simulate fresh process boot: clear RAM caches and run _init_sqlite_db()
    db._mem_claims.clear()
    db._mem_hash_index.clear()
    db._mem_evidence.clear()
    db._mem_research.clear()
    db._init_sqlite_db()

    # Boot must NOT eagerly load claim_research or all claims into _mem_* dicts
    assert len(db._mem_research) == 0, "Boot must not eagerly json.loads() claim_research into RAM"
    assert len(db._mem_claims) == 0, "Boot must not eagerly preload all claims into RAM"

    # Yet reads still succeed seamlessly directly from SQLite!
    fetched = db.get_claim_by_id(row["id"])
    assert fetched is not None and fetched["claim_text"] == "Claim text one"
    fetched_by_hash = db.get_claim_by_hash("hash_np_1")
    assert fetched_by_hash is not None and fetched_by_hash["id"] == row["id"]
    corpus = db.get_claim_research(row["id"])
    assert corpus is not None and corpus["funnel"]["deep_reads_count"] == 2


def test_update_claim_never_creates_null_id_ghost_rows(tmp_path, monkeypatch):
    from backend.db import database as db

    db_file = tmp_path / "no_ghosts.db"
    monkeypatch.setattr(db, "SQLITE_DB_PATH", str(db_file))
    monkeypatch.setattr(db, "supabase", None)
    db._mem_claims.clear()
    db._mem_hash_index.clear()
    db._init_sqlite_db()

    # Updating a non-existent ID must NOT insert a corrupt row with id=None / claim_text=None
    db.update_claim_status("nonexistent-id-123", "completed")
    db.update_claim_verdict("nonexistent-id-123", "True", 0.9, "Low", "reason")

    with sqlite3.connect(str(db_file)) as conn:
        null_rows = conn.execute("SELECT COUNT(*) FROM claims WHERE id IS NULL OR claim_text IS NULL").fetchone()[0]
        total_rows = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    assert null_rows == 0, f"Found {null_rows} corrupt NULL ghost rows in claims table!"
    assert total_rows == 0


def test_verify_claim_sync_persists_clean_uuid_row_without_ghost_duplicates(tmp_path, monkeypatch):
    from backend.main import app
    from backend.db import database as db
    from backend.api import claims as claims_api

    db_file = tmp_path / "verify_fk.db"
    monkeypatch.setattr(db, "SQLITE_DB_PATH", str(db_file))
    monkeypatch.setattr(db, "supabase", None)
    db._mem_claims.clear()
    db._mem_hash_index.clear()
    db._mem_research.clear()
    db._init_sqlite_db()

    fake_research = MagicMock()
    fake_research.gather_evidence_structured.return_value = {
        "supporting_evidence": [
            {"source": "Reuters", "url": "https://www.reuters.com/world/test-1", "text": "Water boils at 100C at sea level according to physics."}
        ],
        "refuting_evidence": [],
        "overall_evidence_confidence": 0.9,
        "research_corpus": {"funnel": {"queries_planned": 2, "queries_executed": 2, "deep_reads_count": 1}},
    }
    fake_research.last_research_result = None

    fake_inv = MagicMock()
    fake_inv.process.return_value = {
        "verdict": "True",
        "confidence": 0.9,
        "severity": "Low",
        "reasoning": "Verified by Reuters.",
    }

    monkeypatch.setattr(claims_api, "get_research_agent", lambda: fake_research)
    monkeypatch.setattr(claims_api, "get_investigator_agent", lambda: fake_inv)

    client = TestClient(app)
    resp = client.post("/api/claims/verify", json={"claim_text": "Water boils at 100C at sea level under standard pressure."})
    assert resp.status_code == 200
    body = resp.json()

    with sqlite3.connect(str(db_file)) as conn:
        rows = conn.execute("SELECT id, claim_hash, claim_text, status, verdict FROM claims").fetchall()
        research_rows = conn.execute("SELECT claim_id FROM claim_research").fetchall()

    assert len(rows) == 1, f"Expected exactly 1 clean claim row, got {rows}"
    row_id, row_hash, row_text, row_status, row_verdict = rows[0]
    assert row_id is not None and row_id != row_hash
    assert row_text is not None
    assert row_status == "completed"
    assert row_verdict in ("TRUE", "True")
    assert len(research_rows) == 1
    assert research_rows[0][0] == row_id, "claim_research.claim_id must match claims.id UUID"
    assert body["claim_id"] == row_id


def test_save_claim_research_returns_false_on_corrupt_sqlite_db(tmp_path, monkeypatch):
    from backend.db import database as db

    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"NOT A VALID SQLITE DATABASE" * 32)
    monkeypatch.setattr(db, "SQLITE_DB_PATH", str(corrupt_db))
    monkeypatch.setattr(db, "supabase", None)

    ok = db.save_claim_research("claim-corrupt-1", {"funnel": {"deep_reads_count": 1}})
    assert ok is False, "save_claim_research must return False when SQLite persistence fails"


def test_investigation_history_enables_wal_and_index(tmp_path, monkeypatch):
    from backend.db import database as db
    from backend.services import investigation_history

    db_file = tmp_path / "history_wal.db"
    monkeypatch.setattr(db, "SQLITE_DB_PATH", str(db_file))
    saved = investigation_history.save_report({
        "_meta": {"agent": "claim_verifier", "query": "Test history query", "generated_at": "2026-12-25T00:00:00Z"},
        "summary": "Summary text",
        "investigation_status": "COMPLETED",
    })
    assert saved["_meta"]["history_status"] == "SAVED"
    fetched = investigation_history.get_report(saved["_meta"]["investigation_id"])
    assert fetched is not None and fetched["summary"] == "Summary text"

    with sqlite3.connect(str(db_file)) as conn:
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        idxs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
    assert journal == "wal"
    assert "idx_investigation_reports_created_at" in idxs


def test_setup_aegis_db_sql_matches_runtime_columns():
    sql = (REPO_ROOT / "backend" / "setup_aegis_db.sql").read_text(encoding="utf-8")
    for token in ("evidence_text", "source_name", "credibility_score", "claim_research", "investigation_reports"):
        assert token in sql, f"backend/setup_aegis_db.sql missing runtime column/table: {token}"
