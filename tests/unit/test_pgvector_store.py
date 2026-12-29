"""Deterministic cosine parity & SQL contract tests for PgVectorPassageStore."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, List

import numpy as np
import pytest

from backend.services.research.pgvector_store import (
    DEFAULT_EMBEDDING_DIM,
    PassageRecord,
    PgVectorPassageStore,
)


def _deterministic_vec(seed: int, dim: int = DEFAULT_EMBEDDING_DIM) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.standard_normal(dim).astype(np.float32)


def _sample_records() -> List[PassageRecord]:
    return [
        PassageRecord(
            passage_id="ps_001",
            evidence_id="ev_001",
            claim_id="claim-a",
            source_url="https://sec.gov/filing/1",
            text="Quarterly revenue increased 14 percent year over year.",
            embedding=_deterministic_vec(101),
            metadata={"source_role": "PRIMARY"},
        ),
        PassageRecord(
            passage_id="ps_002",
            evidence_id="ev_002",
            claim_id="claim-a",
            source_url="https://reuters.com/story/2",
            text="Analysts noted operating margins stabilized after supply chain adjustments.",
            embedding=_deterministic_vec(202),
            metadata={"source_role": "SECONDARY"},
        ),
        PassageRecord(
            passage_id="ps_003",
            evidence_id="ev_003",
            claim_id="claim-b",
            source_url="https://fda.gov/recall/3",
            text="Voluntary recall issued for battery packs manufactured in Q2.",
            embedding=_deterministic_vec(303),
            metadata={"source_role": "PRIMARY"},
        ),
    ]


class _FakePgCursor:
    """In-process PostgreSQL + pgvector `<=>` SQL simulator for contract verification."""

    def __init__(self, shared_rows: dict, executed_sql: list):
        self._rows = shared_rows
        self._executed_sql = executed_sql
        self._result: list = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    @staticmethod
    def _parse_vec(literal: str) -> np.ndarray:
        vals = [float(x) for x in literal.strip("[]").split(",")]
        arr = np.asarray(vals, dtype=np.float32)
        return arr / np.linalg.norm(arr)

    def execute(self, sql: str, params: Any = None):
        self._executed_sql.append((sql.strip(), params))
        norm_sql = " ".join(sql.split()).upper()
        if norm_sql.startswith("INSERT INTO PASSAGE_EMBEDDINGS"):
            pid, eid, cid, url, text, model_name, vec_lit, meta_json = params
            self._rows[pid] = {
                "passage_id": pid,
                "evidence_id": eid,
                "claim_id": cid,
                "source_url": url,
                "text": text,
                "model_name": model_name,
                "embedding": self._parse_vec(vec_lit),
                "metadata": json.loads(meta_json),
            }
            self.rowcount = 1
        elif norm_sql.startswith("SELECT PASSAGE_ID"):
            assert "<=>" in sql, "pgvector search query must use cosine distance operator <=>"
            q_vec = self._parse_vec(params[0])
            claim_filter = params[1] if "WHERE CLAIM_ID = %S" in norm_sql else None
            limit = int(params[-1])
            scored = []
            for row in self._rows.values():
                if claim_filter is not None and row["claim_id"] != claim_filter:
                    continue
                cosine_dist = 1.0 - float(np.dot(row["embedding"], q_vec))
                cosine_score = 1.0 - cosine_dist
                scored.append((cosine_dist, row["passage_id"], row, cosine_score))
            scored.sort(key=lambda item: (item[0], item[1]))
            self._result = [
                (
                    r["passage_id"],
                    r["evidence_id"],
                    r["claim_id"],
                    r["source_url"],
                    r["text"],
                    r["model_name"],
                    r["metadata"],
                    score,
                )
                for _, _, r, score in scored[:limit]
            ]
        elif norm_sql.startswith("SELECT COUNT(*)"):
            if params:
                self._result = [(sum(1 for r in self._rows.values() if r["claim_id"] == params[0]),)]
            else:
                self._result = [(len(self._rows),)]
        elif norm_sql.startswith("DELETE FROM PASSAGE_EMBEDDINGS"):
            cid = params[0]
            keys = [k for k, v in self._rows.items() if v["claim_id"] == cid]
            for k in keys:
                del self._rows[k]
            self.rowcount = len(keys)

    def fetchall(self):
        return list(self._result)

    def fetchone(self):
        return self._result[0] if self._result else None


class _FakePgConnection:
    def __init__(self, shared_rows: dict, executed_sql: list):
        self._rows = shared_rows
        self._executed_sql = executed_sql
        self.committed = False

    def cursor(self):
        return _FakePgCursor(self._rows, self._executed_sql)

    def commit(self):
        self.committed = True

    def close(self):
        return None


def test_pgvector_sqlite_and_memory_cosine_parity(tmp_path):
    records = _sample_records()
    # Query vector aligned close to ps_002
    query_vec = (0.85 * _deterministic_vec(202)) + (0.15 * _deterministic_vec(101))

    pg_rows: dict = {}
    pg_sql: list = []
    pg_store = PgVectorPassageStore(
        pg_connection_factory=lambda: _FakePgConnection(pg_rows, pg_sql),
    )
    sqlite_store = PgVectorPassageStore(sqlite_path=str(tmp_path / "passages.sqlite3"))
    mem_store = PgVectorPassageStore()

    assert pg_store.backend_name == "pgvector"
    assert sqlite_store.backend_name == "sqlite"
    assert mem_store.backend_name == "memory"

    for store in (pg_store, sqlite_store, mem_store):
        assert store.upsert_passages(records) == 3
        assert store.count() == 3
        assert store.count(claim_id="claim-a") == 2

    pg_hits = pg_store.search(query_vec, top_k=3)
    sqlite_hits = sqlite_store.search(query_vec, top_k=3)
    mem_hits = mem_store.search(query_vec, top_k=3)

    assert [h.passage_id for h in pg_hits] == [h.passage_id for h in sqlite_hits] == [h.passage_id for h in mem_hits]
    assert pg_hits[0].passage_id == "ps_002"
    for p_hit, s_hit, m_hit in zip(pg_hits, sqlite_hits, mem_hits):
        assert p_hit.score == pytest.approx(s_hit.score, abs=1e-5)
        assert s_hit.score == pytest.approx(m_hit.score, abs=1e-6)
        assert p_hit.metadata == s_hit.metadata == m_hit.metadata

    # Verify pgvector HNSW ef_search & `<=>` SQL contract
    assert any("SET LOCAL hnsw.ef_search" in sql for sql, _ in pg_sql)
    assert any("<=>" in sql for sql, _ in pg_sql)

    # Claim filtering and deletion parity
    for store in (pg_store, sqlite_store, mem_store):
        claim_a_hits = store.search(query_vec, top_k=5, claim_id="claim-a")
        assert {h.passage_id for h in claim_a_hits} == {"ps_001", "ps_002"}
        assert store.delete_by_claim("claim-a") == 2
        assert store.count() == 1


def test_pgvector_store_rejects_invalid_embeddings():
    store = PgVectorPassageStore()
    with pytest.raises(ValueError, match="dimension"):
        store.upsert_passages([PassageRecord("p1", "e1", "text", [0.1, 0.2])])
    with pytest.raises(ValueError, match="NaN or Inf"):
        bad = np.ones(DEFAULT_EMBEDDING_DIM, dtype=np.float32)
        bad[0] = np.nan
        store.upsert_passages([PassageRecord("p1", "e1", "text", bad)])
    with pytest.raises(ValueError, match="non-zero"):
        store.upsert_passages([PassageRecord("p1", "e1", "text", np.zeros(DEFAULT_EMBEDDING_DIM, dtype=np.float32))])


def test_setup_aegis_db_sql_declares_pgvector_hnsw_index():
    sql = (Path(__file__).resolve().parents[2] / "backend" / "setup_aegis_db.sql").read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS vector;" in sql
    assert "CREATE TABLE IF NOT EXISTS passage_embeddings" in sql
    assert "embedding vector(384)" in sql
    assert "USING hnsw (embedding vector_cosine_ops)" in sql
