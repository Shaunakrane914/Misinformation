"""PostgreSQL/pgvector HNSW passage store with exact SQLite & in-memory fallbacks.

Provides a unified 384-dimensional cosine similarity interface (`PgVectorPassageStore`)
that uses PostgreSQL `pgvector` (`<=>` cosine distance + HNSW index) when a PostgreSQL
DSN is configured, and falls back transparently to SQLite BLOB storage or pure in-memory
storage with identical cosine-similarity semantics for local development and offline tests.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_DIM = 384
DEFAULT_MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


@dataclass(frozen=True)
class PassageRecord:
    """Single passage and its dense embedding vector."""

    passage_id: str
    evidence_id: str
    text: str
    embedding: Sequence[float]
    claim_id: Optional[str] = None
    source_url: str = ""
    model_name: str = DEFAULT_MODEL_NAME
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PassageSearchHit:
    """Ranked passage hit returned by cosine similarity search."""

    passage_id: str
    evidence_id: str
    claim_id: Optional[str]
    source_url: str
    text: str
    score: float
    model_name: str
    metadata: Dict[str, Any] = field(default_factory=dict)


def _validate_and_normalize(vec: Sequence[float], dim: int = DEFAULT_EMBEDDING_DIM) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    if arr.shape != (dim,):
        raise ValueError(f"Expected embedding of dimension {dim}, got shape {arr.shape}")
    if not np.isfinite(arr).all():
        raise ValueError("Embedding contains NaN or Inf values")
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-12:
        raise ValueError("Embedding vector must be non-zero for cosine similarity")
    return (arr / norm).astype(np.float32)


def _vector_literal(arr: np.ndarray) -> str:
    return "[" + ",".join(f"{float(x):.8f}" for x in arr.tolist()) + "]"


class PgVectorPassageStore:
    """Unified passage embedding store supporting pgvector (HNSW), SQLite, and memory."""

    def __init__(
        self,
        *,
        dsn: Optional[str] = None,
        sqlite_path: Optional[str] = None,
        dim: int = DEFAULT_EMBEDDING_DIM,
        hnsw_ef_search: int = 64,
        pg_connection_factory: Optional[Any] = None,
    ) -> None:
        self.dim = int(dim)
        self.hnsw_ef_search = max(16, int(hnsw_ef_search))
        self._dsn = dsn if dsn is not None else os.getenv("AEGIS_PGVECTOR_DSN", "").strip() or None
        self._sqlite_path = sqlite_path
        self._pg_connection_factory = pg_connection_factory
        self._lock = threading.Lock()
        self._memory: Dict[str, tuple[PassageRecord, np.ndarray]] = {}

        if self._dsn or self._pg_connection_factory is not None:
            self._backend = "pgvector"
        elif self._sqlite_path:
            self._backend = "sqlite"
            self._init_sqlite()
        else:
            self._backend = "memory"

    @property
    def backend_name(self) -> str:
        return self._backend

    # ── SQLite fallback setup ────────────────────────────────────────────────

    def _init_sqlite(self) -> None:
        assert self._sqlite_path is not None
        with sqlite3.connect(self._sqlite_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS passage_embeddings (
                    passage_id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL,
                    claim_id TEXT,
                    source_url TEXT NOT NULL DEFAULT '',
                    text TEXT NOT NULL,
                    model_name TEXT NOT NULL DEFAULT 'sentence-transformers/all-MiniLM-L6-v2',
                    embedding BLOB NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sqlite_pe_claim_id ON passage_embeddings(claim_id)"
            )
            conn.commit()

    # ── PostgreSQL / pgvector connection helper ──────────────────────────────

    def _open_pg_connection(self):
        if self._pg_connection_factory is not None:
            conn = self._pg_connection_factory()
        else:
            import psycopg2

            conn = psycopg2.connect(self._dsn)
        try:
            from pgvector.psycopg2 import register_vector

            register_vector(conn)
        except Exception as exc:
            logger.debug("[PgVectorPassageStore] register_vector skipped: %s", type(exc).__name__)
        return conn

    def ensure_pgvector_schema(self) -> None:
        """Idempotently create pgvector extension, table, and HNSW cosine index."""
        if self._backend != "pgvector":
            return
        ddl = (
            "CREATE EXTENSION IF NOT EXISTS vector;",
            f"""
            CREATE TABLE IF NOT EXISTS passage_embeddings (
                passage_id text PRIMARY KEY,
                evidence_id text NOT NULL,
                claim_id uuid,
                source_url text,
                text text NOT NULL,
                model_name text NOT NULL DEFAULT '{DEFAULT_MODEL_NAME}',
                embedding vector({self.dim}) NOT NULL,
                metadata jsonb NOT NULL DEFAULT '{{}}'::jsonb,
                created_at timestamptz NOT NULL DEFAULT now()
            );
            """,
            """
            CREATE INDEX IF NOT EXISTS idx_passage_embeddings_hnsw
            ON passage_embeddings USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64);
            """,
        )
        conn = self._open_pg_connection()
        try:
            with conn.cursor() as cur:
                for stmt in ddl:
                    cur.execute(stmt)
            conn.commit()
        finally:
            conn.close()

    # ── Core operations ──────────────────────────────────────────────────────

    def upsert_passages(self, records: Iterable[PassageRecord]) -> int:
        prepared: List[tuple[PassageRecord, np.ndarray]] = []
        for rec in records:
            if not rec.passage_id or not rec.evidence_id:
                raise ValueError("passage_id and evidence_id are required")
            norm_vec = _validate_and_normalize(rec.embedding, dim=self.dim)
            prepared.append((rec, norm_vec))
        if not prepared:
            return 0

        if self._backend == "pgvector":
            sql = """
                INSERT INTO passage_embeddings
                    (passage_id, evidence_id, claim_id, source_url, text, model_name, embedding, metadata)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s::vector, %s::jsonb)
                ON CONFLICT (passage_id) DO UPDATE SET
                    evidence_id = EXCLUDED.evidence_id,
                    claim_id = EXCLUDED.claim_id,
                    source_url = EXCLUDED.source_url,
                    text = EXCLUDED.text,
                    model_name = EXCLUDED.model_name,
                    embedding = EXCLUDED.embedding,
                    metadata = EXCLUDED.metadata
            """
            conn = self._open_pg_connection()
            try:
                with conn.cursor() as cur:
                    for rec, vec in prepared:
                        cur.execute(
                            sql,
                            (
                                rec.passage_id,
                                rec.evidence_id,
                                rec.claim_id,
                                rec.source_url,
                                rec.text,
                                rec.model_name,
                                _vector_literal(vec),
                                json.dumps(rec.metadata or {}, sort_keys=True),
                            ),
                        )
                conn.commit()
            finally:
                conn.close()
            return len(prepared)

        if self._backend == "sqlite":
            assert self._sqlite_path is not None
            with self._lock, sqlite3.connect(self._sqlite_path) as conn:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO passage_embeddings
                        (passage_id, evidence_id, claim_id, source_url, text, model_name, embedding, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            rec.passage_id,
                            rec.evidence_id,
                            rec.claim_id,
                            rec.source_url,
                            rec.text,
                            rec.model_name,
                            vec.tobytes(),
                            json.dumps(rec.metadata or {}, sort_keys=True),
                        )
                        for rec, vec in prepared
                    ],
                )
                conn.commit()
            return len(prepared)

        with self._lock:
            for rec, vec in prepared:
                self._memory[rec.passage_id] = (rec, vec)
        return len(prepared)

    def search(
        self,
        query_embedding: Sequence[float],
        *,
        top_k: int = 8,
        claim_id: Optional[str] = None,
        min_score: Optional[float] = None,
    ) -> List[PassageSearchHit]:
        if top_k <= 0:
            return []
        q_vec = _validate_and_normalize(query_embedding, dim=self.dim)

        if self._backend == "pgvector":
            q_lit = _vector_literal(q_vec)
            where_clause = "WHERE claim_id = %s" if claim_id is not None else ""
            params: List[Any] = [q_lit]
            if claim_id is not None:
                params.append(claim_id)
            params.extend([q_lit, int(top_k)])
            sql = f"""
                SELECT passage_id, evidence_id, claim_id, source_url, text, model_name, metadata,
                       1.0 - (embedding <=> %s::vector) AS cosine_score
                FROM passage_embeddings
                {where_clause}
                ORDER BY embedding <=> %s::vector ASC, passage_id ASC
                LIMIT %s
            """
            conn = self._open_pg_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL hnsw.ef_search = %s", (self.hnsw_ef_search,))
                    cur.execute(sql, tuple(params))
                    rows = cur.fetchall()
            finally:
                conn.close()

            hits: List[PassageSearchHit] = []
            for row in rows:
                pid, eid, cid, url, text, model_name, meta, score = row
                score_f = float(score)
                if min_score is not None and score_f < min_score:
                    continue
                parsed_meta = json.loads(meta) if isinstance(meta, str) else dict(meta or {})
                hits.append(
                    PassageSearchHit(
                        passage_id=str(pid),
                        evidence_id=str(eid),
                        claim_id=str(cid) if cid is not None else None,
                        source_url=str(url or ""),
                        text=str(text),
                        score=score_f,
                        model_name=str(model_name or DEFAULT_MODEL_NAME),
                        metadata=parsed_meta,
                    )
                )
            return hits

        candidates: List[tuple[PassageRecord, np.ndarray]] = []
        if self._backend == "sqlite":
            assert self._sqlite_path is not None
            with self._lock, sqlite3.connect(self._sqlite_path) as conn:
                if claim_id is not None:
                    rows = conn.execute(
                        """
                        SELECT passage_id, evidence_id, claim_id, source_url, text, model_name, embedding, metadata_json
                        FROM passage_embeddings WHERE claim_id = ?
                        """,
                        (claim_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT passage_id, evidence_id, claim_id, source_url, text, model_name, embedding, metadata_json
                        FROM passage_embeddings
                        """
                    ).fetchall()
            for pid, eid, cid, url, text, model_name, blob, meta_json in rows:
                vec = np.frombuffer(blob, dtype=np.float32).copy()
                rec = PassageRecord(
                    passage_id=pid,
                    evidence_id=eid,
                    claim_id=cid,
                    source_url=url or "",
                    text=text,
                    embedding=vec,
                    model_name=model_name or DEFAULT_MODEL_NAME,
                    metadata=json.loads(meta_json or "{}"),
                )
                candidates.append((rec, vec))
        else:
            with self._lock:
                for rec, vec in self._memory.values():
                    if claim_id is not None and rec.claim_id != claim_id:
                        continue
                    candidates.append((rec, vec))

        if not candidates:
            return []

        matrix = np.vstack([vec for _, vec in candidates])
        # Exact cosine similarity = 1 - cosine_distance, matching pgvector `<=>`
        scores = matrix @ q_vec
        ranked = sorted(
            zip(candidates, scores.tolist()),
            key=lambda pair: (-float(pair[1]), pair[0][0].passage_id),
        )
        hits = []
        for (rec, _), score_val in ranked:
            score_f = float(score_val)
            if min_score is not None and score_f < min_score:
                continue
            hits.append(
                PassageSearchHit(
                    passage_id=rec.passage_id,
                    evidence_id=rec.evidence_id,
                    claim_id=rec.claim_id,
                    source_url=rec.source_url,
                    text=rec.text,
                    score=score_f,
                    model_name=rec.model_name,
                    metadata=dict(rec.metadata),
                )
            )
            if len(hits) >= top_k:
                break
        return hits

    def count(self, *, claim_id: Optional[str] = None) -> int:
        if self._backend == "pgvector":
            conn = self._open_pg_connection()
            try:
                with conn.cursor() as cur:
                    if claim_id is not None:
                        cur.execute("SELECT COUNT(*) FROM passage_embeddings WHERE claim_id = %s", (claim_id,))
                    else:
                        cur.execute("SELECT COUNT(*) FROM passage_embeddings")
                    row = cur.fetchone()
                    return int(row[0]) if row else 0
            finally:
                conn.close()

        if self._backend == "sqlite":
            assert self._sqlite_path is not None
            with self._lock, sqlite3.connect(self._sqlite_path) as conn:
                if claim_id is not None:
                    row = conn.execute(
                        "SELECT COUNT(*) FROM passage_embeddings WHERE claim_id = ?", (claim_id,)
                    ).fetchone()
                else:
                    row = conn.execute("SELECT COUNT(*) FROM passage_embeddings").fetchone()
                return int(row[0]) if row else 0

        with self._lock:
            if claim_id is not None:
                return sum(1 for rec, _ in self._memory.values() if rec.claim_id == claim_id)
            return len(self._memory)

    def delete_by_claim(self, claim_id: str) -> int:
        if self._backend == "pgvector":
            conn = self._open_pg_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM passage_embeddings WHERE claim_id = %s", (claim_id,))
                    deleted = cur.rowcount or 0
                conn.commit()
                return int(deleted)
            finally:
                conn.close()

        if self._backend == "sqlite":
            assert self._sqlite_path is not None
            with self._lock, sqlite3.connect(self._sqlite_path) as conn:
                cur = conn.execute("DELETE FROM passage_embeddings WHERE claim_id = ?", (claim_id,))
                conn.commit()
                return int(cur.rowcount or 0)

        with self._lock:
            to_remove = [pid for pid, (rec, _) in self._memory.items() if rec.claim_id == claim_id]
            for pid in to_remove:
                self._memory.pop(pid, None)
            return len(to_remove)
