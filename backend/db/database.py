"""
Database Module

Supabase and local SQLite persistence for Aegis Protocol.
Uses WAL mode, foreign keys, secondary indexes, contextlib-closed connections,
on-demand SQLite reads (no import-time full-DB preload), and honest error reporting.
"""

from __future__ import annotations

from collections import OrderedDict
from contextlib import closing, contextmanager
from datetime import datetime
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any, Dict, Iterator, List, Optional
import uuid

from supabase import create_client, Client
from backend.core.settings import settings
from backend.infrastructure.worker_pool_lru import shared_claim_cache

logger = logging.getLogger(__name__)


def _invalidate_claim_cache(claim_id: str) -> None:
    if claim_id:
        shared_claim_cache.invalidate(f"claim:{claim_id}")

# Initialize Supabase client
SUPABASE_URL = settings.supabase_url
SUPABASE_KEY = settings.supabase_write_key

supabase: Optional[Client] = None
if not SUPABASE_URL or not SUPABASE_KEY:
    logger.warning("[Database] Supabase server credentials unavailable. Using local SQLite persistence.")
else:
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
        logger.info("[Database] Supabase client initialized successfully")
    except Exception as e:
        logger.error(f"[Database] Failed to initialize Supabase client: {type(e).__name__}: {e}")
        supabase = None

# Bounded write-through caches (retained for backward compatibility with tests/conftest.py)
_MEM_CACHE_MAX = 512
_mem_claims: Dict[str, Dict] = OrderedDict()
_mem_hash_index: Dict[str, str] = OrderedDict()
_mem_evidence: Dict[str, List[Dict]] = OrderedDict()
_mem_research: Dict[str, Dict] = OrderedDict()

SQLITE_DB_PATH = settings.sqlite_db_path
SQLITE_SCHEMA_VERSION = 1


def _cache_put(store: Dict[str, Any], key: str, value: Any) -> None:
    if isinstance(store, OrderedDict):
        if key in store:
            store.move_to_end(key, last=True)
        elif len(store) >= _MEM_CACHE_MAX:
            store.popitem(last=False)
    store[key] = value


@contextmanager
def _sqlite_connection() -> Iterator[sqlite3.Connection]:
    """Open a properly configured, deterministically closed SQLite connection."""
    db_path = SQLITE_DB_PATH
    if db_path != ":memory:":
        Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path, timeout=5.0)) as conn:
        if db_path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=2000")
        conn.execute("PRAGMA temp_store=MEMORY")
        yield conn


def _init_sqlite_db() -> bool:
    """Initialize local SQLite schema, PRAGMAs, and indexes without preloading rows into RAM."""
    try:
        with _sqlite_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS claims (
                    id TEXT PRIMARY KEY,
                    claim_hash TEXT UNIQUE,
                    claim_text TEXT,
                    normalized_text TEXT,
                    source_url TEXT,
                    status TEXT,
                    verdict TEXT,
                    confidence REAL,
                    severity TEXT,
                    reasoning TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS evidence (
                    id TEXT PRIMARY KEY,
                    claim_id TEXT,
                    evidence_text TEXT,
                    summary TEXT,
                    source_url TEXT,
                    source_name TEXT,
                    credibility_score REAL,
                    stance TEXT,
                    created_at TEXT
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS claim_research (
                    claim_id TEXT PRIMARY KEY,
                    funnel_json TEXT,
                    corpus_json TEXT,
                    created_at TEXT
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS claim_job_leases (
                    claim_id TEXT PRIMARY KEY,
                    worker_id TEXT NOT NULL,
                    lease_expires_at REAL NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_claims_created_at ON claims(created_at DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_claims_status ON claims(status)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_evidence_claim_id ON evidence(claim_id)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_claim_leases_expiry ON claim_job_leases(lease_expires_at)")
            cur.execute(f"PRAGMA user_version = {SQLITE_SCHEMA_VERSION}")
            conn.commit()
        logger.info(f"[Database] SQLite persistence initialized (WAL + indexes, lazy reads): {SQLITE_DB_PATH}")
        return True
    except Exception as e:
        logger.warning(f"[Database] SQLite init failed: {type(e).__name__}: {e}")
        return False


_init_sqlite_db()


def _row_to_claim(row: tuple) -> Dict[str, Any]:
    return {
        "id": row[0],
        "claim_hash": row[1],
        "claim_text": row[2],
        "normalized_text": row[3],
        "source_url": row[4],
        "status": row[5],
        "verdict": row[6],
        "confidence": row[7],
        "severity": row[8],
        "reasoning": row[9],
        "created_at": row[10],
        "updated_at": row[11],
    }


def _row_to_evidence(row: tuple) -> Dict[str, Any]:
    return {
        "id": row[0],
        "claim_id": row[1],
        "evidence_text": row[2],
        "summary": row[3],
        "source_url": row[4],
        "source_name": row[5],
        "credibility_score": row[6],
        "stance": row[7],
        "created_at": row[8],
    }


def _sqlite_upsert_claim(row: Dict[str, Any]) -> bool:
    if not row or not row.get("id"):
        logger.warning("[Database] Refusing to persist claim row without primary key id")
        return False
    try:
        with _sqlite_connection() as conn:
            conn.execute("""
                INSERT INTO claims (
                    id, claim_hash, claim_text, normalized_text, source_url,
                    status, verdict, confidence, severity, reasoning, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    claim_hash = COALESCE(excluded.claim_hash, claims.claim_hash),
                    claim_text = COALESCE(excluded.claim_text, claims.claim_text),
                    normalized_text = COALESCE(excluded.normalized_text, claims.normalized_text),
                    source_url = COALESCE(excluded.source_url, claims.source_url),
                    status = excluded.status,
                    verdict = COALESCE(excluded.verdict, claims.verdict),
                    confidence = CASE WHEN excluded.verdict IS NOT NULL THEN excluded.confidence ELSE claims.confidence END,
                    severity = COALESCE(excluded.severity, claims.severity),
                    reasoning = COALESCE(excluded.reasoning, claims.reasoning),
                    updated_at = excluded.updated_at
            """, (
                row.get("id"), row.get("claim_hash"), row.get("claim_text"), row.get("normalized_text"),
                row.get("source_url"), row.get("status"), row.get("verdict"), row.get("confidence"),
                row.get("severity"), row.get("reasoning"), row.get("created_at"), row.get("updated_at"),
            ))
            conn.commit()
        return True
    except Exception as e:
        logger.warning(f"[Database] SQLite claim upsert failed: {type(e).__name__}: {e}")
        return False


def _sqlite_insert_evidence(row: Dict[str, Any]) -> bool:
    if not row or not row.get("id") or not row.get("claim_id"):
        logger.warning("[Database] Refusing to persist evidence row without id/claim_id")
        return False
    try:
        with _sqlite_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO evidence (
                    id, claim_id, evidence_text, summary, source_url, source_name,
                    credibility_score, stance, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                row.get("id"), row.get("claim_id"), row.get("evidence_text"), row.get("summary"),
                row.get("source_url"), row.get("source_name"), row.get("credibility_score"),
                row.get("stance"), row.get("created_at"),
            ))
            conn.commit()
        return True
    except Exception as e:
        logger.warning(f"[Database] SQLite evidence insert failed: {type(e).__name__}: {e}")
        return False


def _sqlite_fetch_claim_by_id(claim_id: str) -> Optional[Dict[str, Any]]:
    try:
        with _sqlite_connection() as conn:
            row = conn.execute(
                "SELECT id, claim_hash, claim_text, normalized_text, source_url, status, verdict, "
                "confidence, severity, reasoning, created_at, updated_at FROM claims WHERE id = ?",
                (str(claim_id),),
            ).fetchone()
            return _row_to_claim(row) if row else None
    except Exception as e:
        logger.warning(f"[Database] SQLite fetch claim by id failed: {type(e).__name__}: {e}")
        return None


def _sqlite_fetch_claim_by_hash(claim_hash: str) -> Optional[Dict[str, Any]]:
    try:
        with _sqlite_connection() as conn:
            row = conn.execute(
                "SELECT id, claim_hash, claim_text, normalized_text, source_url, status, verdict, "
                "confidence, severity, reasoning, created_at, updated_at FROM claims WHERE claim_hash = ?",
                (str(claim_hash),),
            ).fetchone()
            return _row_to_claim(row) if row else None
    except Exception as e:
        logger.warning(f"[Database] SQLite fetch claim by hash failed: {type(e).__name__}: {e}")
        return None


def _mem_insert_claim(
    claim_hash: str,
    claim_text: str,
    normalized_text: str,
    source_url: Optional[str] = None,
) -> Dict[str, Any]:
    existing = _sqlite_fetch_claim_by_hash(claim_hash)
    if existing:
        _cache_put(_mem_claims, existing["id"], existing)
        _cache_put(_mem_hash_index, claim_hash, existing["id"])
        return existing

    claim_id = str(uuid.uuid4())
    now = datetime.utcnow().isoformat()
    row = {
        "id": claim_id,
        "claim_hash": claim_hash,
        "claim_text": claim_text,
        "normalized_text": normalized_text,
        "source_url": source_url,
        "status": "pending",
        "verdict": None,
        "confidence": None,
        "severity": None,
        "reasoning": None,
        "created_at": now,
        "updated_at": now,
    }
    persisted = _sqlite_upsert_claim(row)
    if persisted:
        _cache_put(_mem_claims, claim_id, row)
        _cache_put(_mem_hash_index, claim_hash, claim_id)
        logger.info(f"[Database] [SQLite] Claim inserted with ID: {claim_id}")
    else:
        row["persisted"] = False
    return row


def insert_claim(
    claim_hash: str,
    claim_text: str,
    normalized_text: str,
    source_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Insert a new claim into Supabase with automatic SQLite fallback."""
    logger.info(f"[Database] Inserting claim with hash: {claim_hash}")

    if supabase:
        try:
            data = {
                "claim_hash": claim_hash,
                "claim_text": claim_text,
                "normalized_text": normalized_text,
                "source_url": source_url,
                "status": "pending",
                "verdict": None,
                "confidence": None,
                "severity": None,
                "reasoning": None,
            }
            response = supabase.table("claims").insert(data).execute()
            if response.data:
                claim_row = response.data[0]
                cid = str(claim_row.get("id"))
                _cache_put(_mem_claims, cid, claim_row)
                _cache_put(_mem_hash_index, claim_hash, cid)
                return claim_row
        except Exception as e:
            logger.warning(f"[Database] Supabase insert failed ({e}), using SQLite fallback.")

    return _mem_insert_claim(claim_hash, claim_text, normalized_text, source_url=source_url)


def get_claim_by_hash(claim_hash: str) -> Optional[Dict[str, Any]]:
    """Retrieve a claim by its SHA-256 hash."""
    if not claim_hash:
        return None
    if supabase:
        try:
            response = supabase.table("claims").select("*").eq("claim_hash", claim_hash).execute()
            if response.data:
                return response.data[0]
            return None
        except Exception as e:
            logger.warning(f"[Database] Supabase fetch by hash failed ({e}), checking SQLite.")

    claim_id = _mem_hash_index.get(claim_hash)
    if claim_id and claim_id in _mem_claims:
        return _mem_claims[claim_id]

    row = _sqlite_fetch_claim_by_hash(claim_hash)
    if row:
        _cache_put(_mem_claims, row["id"], row)
        _cache_put(_mem_hash_index, claim_hash, row["id"])
    return row


def get_claim_by_id(claim_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve a claim by its primary key ID (with hash lookup fallback)."""
    if not claim_id:
        return None
    cid = str(claim_id)
    if supabase:
        try:
            response = supabase.table("claims").select("*").eq("id", cid).execute()
            if response.data:
                return response.data[0]
        except Exception as e:
            logger.warning(f"[Database] Supabase fetch by ID failed ({e}), checking SQLite.")

    cached = _mem_claims.get(cid)
    if cached is not None:
        return cached

    row = _sqlite_fetch_claim_by_id(cid) or _sqlite_fetch_claim_by_hash(cid)
    if row:
        _cache_put(_mem_claims, row["id"], row)
        if row.get("claim_hash"):
            _cache_put(_mem_hash_index, row["claim_hash"], row["id"])
    return row


def get_all_claims(limit: int = 50) -> List[Dict[str, Any]]:
    """Retrieve recent claims ordered newest-first."""
    bounded = max(1, min(int(limit), 500))
    if supabase:
        try:
            resp = supabase.table("claims").select("*").order("created_at", desc=True).limit(bounded).execute()
            if resp.data:
                return resp.data
        except Exception as e:
            logger.warning(f"[Database] get_all_claims Supabase fallback: {e}")

    try:
        with _sqlite_connection() as conn:
            rows = conn.execute(
                "SELECT id, claim_hash, claim_text, normalized_text, source_url, status, verdict, "
                "confidence, severity, reasoning, created_at, updated_at "
                "FROM claims WHERE id IS NOT NULL ORDER BY created_at DESC LIMIT ?",
                (bounded,),
            ).fetchall()
            return [_row_to_claim(r) for r in rows]
    except Exception as e:
        logger.warning(f"[Database] SQLite get_all_claims failed: {type(e).__name__}: {e}")
        return list(_mem_claims.values())[:bounded]


def update_claim_status(claim_id: str, status: str) -> Dict[str, Any]:
    """Update claim processing status without ever creating ghost NULL rows."""
    cid = str(claim_id)
    logger.info(f"[Database] Updating claim status: ID={cid}, status={status}")

    if supabase:
        try:
            now = datetime.utcnow().isoformat()
            response = supabase.table("claims").update({"status": status, "updated_at": now}).eq("id", cid).execute()
            if response.data:
                claim_row = response.data[0]
                _cache_put(_mem_claims, str(claim_row.get("id") or cid), claim_row)
                _sqlite_upsert_claim(claim_row)
                return claim_row
        except Exception as e:
            logger.warning(f"[Database] Supabase status update failed ({e}), updating SQLite.")

    row = get_claim_by_id(cid)
    if not row or not row.get("id"):
        logger.warning(f"[Database] Cannot update status for unknown claim_id={cid}; skipping ghost insert")
        return {}

    updated = {**row, "status": status, "updated_at": datetime.utcnow().isoformat()}
    if _sqlite_upsert_claim(updated):
        _cache_put(_mem_claims, updated["id"], updated)
    _invalidate_claim_cache(updated["id"])
    _invalidate_claim_cache(cid)
    return updated


def update_claim_verdict(
    claim_id: str,
    verdict: str,
    confidence: Optional[float],
    severity: str,
    reasoning: str,
) -> Dict[str, Any]:
    """Update claim with final verification verdict without creating ghost rows."""
    cid = str(claim_id)
    logger.info(f"[Database] Updating claim verdict: ID={cid}, verdict={verdict}, confidence={confidence}")

    if supabase:
        try:
            now = datetime.utcnow().isoformat()
            data = {
                "verdict": verdict,
                "confidence": confidence,
                "severity": severity,
                "reasoning": reasoning,
                "status": "completed",
                "updated_at": now,
            }
            response = supabase.table("claims").update(data).eq("id", cid).execute()
            if response.data:
                claim_row = response.data[0]
                _cache_put(_mem_claims, str(claim_row.get("id") or cid), claim_row)
                _sqlite_upsert_claim(claim_row)
                return claim_row
        except Exception as e:
            logger.warning(f"[Database] Supabase verdict update failed ({e}), updating SQLite.")

    row = get_claim_by_id(cid)
    if not row or not row.get("id"):
        logger.warning(f"[Database] Cannot update verdict for unknown claim_id={cid}; skipping ghost insert")
        return {}

    updated = {
        **row,
        "verdict": verdict,
        "confidence": confidence,
        "severity": severity,
        "reasoning": reasoning,
        "status": "completed",
        "updated_at": datetime.utcnow().isoformat(),
    }
    if _sqlite_upsert_claim(updated):
        _cache_put(_mem_claims, updated["id"], updated)
    _invalidate_claim_cache(updated["id"])
    _invalidate_claim_cache(cid)
    return updated


def insert_evidence(
    claim_id: str,
    evidence_text: str = "",
    source_url: Optional[str] = None,
    source_name: Optional[str] = "Source",
    credibility_score: float = 0.8,
    stance: str = "neutral",
    summary: Optional[str] = None,
    **kwargs,
) -> Dict[str, Any]:
    """Insert evidence linked to a claim."""
    text_content = evidence_text or summary or ""
    cid = str(claim_id)
    logger.info(f"[Database] Inserting evidence for claim ID: {cid}")

    if supabase:
        try:
            data = {
                "claim_id": cid,
                "evidence_text": text_content,
                "source_url": source_url,
                "source_name": source_name or "Source",
                "credibility_score": credibility_score,
                "stance": stance,
            }
            response = supabase.table("evidence").insert(data).execute()
            if response.data:
                evidence_row = response.data[0]
                _sqlite_insert_evidence(evidence_row)
                return evidence_row
        except Exception as e:
            logger.warning(f"[Database] Supabase insert evidence failed ({e}), writing SQLite.")

    evidence_id = str(uuid.uuid4())
    row = {
        "id": evidence_id,
        "claim_id": cid,
        "evidence_text": text_content,
        "summary": text_content,
        "source_url": source_url,
        "source_name": source_name,
        "credibility_score": credibility_score,
        "stance": stance,
        "created_at": datetime.utcnow().isoformat(),
    }
    if _sqlite_insert_evidence(row):
        existing_list = _mem_evidence.get(cid, [])
        existing_list.append(row)
        _cache_put(_mem_evidence, cid, existing_list)
        _invalidate_claim_cache(cid)
    else:
        row["persisted"] = False
    return row


def get_evidence_by_claim_id(claim_id: str) -> List[Dict[str, Any]]:
    """Retrieve all evidence linked to a claim ID."""
    cid = str(claim_id)
    if supabase:
        try:
            response = supabase.table("evidence").select("*").eq("claim_id", cid).execute()
            if response.data:
                return response.data
        except Exception as e:
            logger.warning(f"[Database] Supabase get evidence failed ({e}), checking SQLite.")

    if cid in _mem_evidence:
        return list(_mem_evidence[cid])

    try:
        with _sqlite_connection() as conn:
            rows = conn.execute(
                "SELECT id, claim_id, evidence_text, summary, source_url, source_name, "
                "credibility_score, stance, created_at FROM evidence WHERE claim_id = ? ORDER BY created_at ASC",
                (cid,),
            ).fetchall()
            items = [_row_to_evidence(r) for r in rows]
            if items:
                _cache_put(_mem_evidence, cid, items)
            return items
    except Exception as e:
        logger.warning(f"[Database] SQLite get_evidence_by_claim_id failed: {type(e).__name__}: {e}")
        return []


# Aliases for compatibility
update_claim_final_result = update_claim_verdict


# ─────────────────────────────────────────────────────────────────────────────
# CLAIM RESEARCH CORPUS OPERATIONS
# ─────────────────────────────────────────────────────────────────────────────

def save_claim_research(claim_id: str, corpus: Dict[str, Any]) -> bool:
    """Save full research corpus and funnel metrics; returns False if persistence fails."""
    if not claim_id or not corpus:
        return False

    cid = str(claim_id)
    raw_funnel = corpus.get("funnel") or {}
    funnel = {
        "queries_planned": raw_funnel.get("queries_planned") or corpus.get("queries_planned") or 0,
        "queries_executed": raw_funnel.get("queries_executed") or corpus.get("queries_executed") or 0,
        "candidates_found": raw_funnel.get("candidates_found") or len(corpus.get("raw_candidates", [])) or corpus.get("candidates_found") or 0,
        "candidates_ranked": raw_funnel.get("candidates_ranked") or len(corpus.get("ranked_candidates", [])) or corpus.get("candidates_ranked") or 0,
        "deep_reads_count": raw_funnel.get("deep_reads_count") or len(corpus.get("deep_read_sources", [])) or corpus.get("deep_read_success") or 0,
        "primary_sources_count": raw_funnel.get("primary_sources_count") or len(corpus.get("primary_sources", [])) or corpus.get("primary_sources_found") or 0,
        "independent_groups_count": raw_funnel.get("independent_groups_count") or len(corpus.get("corroboration_groups", [])) or corpus.get("independent_source_groups") or 0,
        "contradictions_count": raw_funnel.get("contradictions_count") or len(corpus.get("contradictions", [])) or corpus.get("contradictions_found") or 0,
        "findings_count": raw_funnel.get("findings_count") or len(corpus.get("grounded_findings", [])) or corpus.get("findings_count") or 0,
    }
    created_at = datetime.utcnow().isoformat()

    try:
        funnel_json = json.dumps(funnel, default=str)
        corpus_json = json.dumps(corpus, default=str)
        with _sqlite_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO claim_research (claim_id, funnel_json, corpus_json, created_at)
                VALUES (?, ?, ?, ?)
            """, (cid, funnel_json, corpus_json, created_at))
            conn.commit()
    except Exception as e_sql:
        logger.warning(f"[Database] SQLite save_claim_research failed for {cid}: {type(e_sql).__name__}: {e_sql}")
        return False

    _cache_put(_mem_research, cid, {
        "claim_id": cid,
        "funnel": funnel,
        "corpus": corpus,
        "created_at": created_at,
    })
    _invalidate_claim_cache(cid)
    return True


def get_claim_research(claim_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve full research corpus by claim_id."""
    if not claim_id:
        return None
    cid = str(claim_id)
    if cid in _mem_research and _mem_research[cid].get("corpus") is not None:
        return _mem_research[cid].get("corpus")

    try:
        with _sqlite_connection() as conn:
            row = conn.execute("SELECT corpus_json FROM claim_research WHERE claim_id = ?", (cid,)).fetchone()
            if row and row[0]:
                corpus_data = json.loads(row[0])
                entry = dict(_mem_research.get(cid) or {"claim_id": cid})
                entry["corpus"] = corpus_data
                _cache_put(_mem_research, cid, entry)
                return corpus_data
    except Exception as e:
        logger.warning(f"[Database] SQLite get_claim_research error: {type(e).__name__}: {e}")
    return None


def get_claim_research_funnel(claim_id: str) -> Optional[Dict[str, Any]]:
    """Retrieve lightweight funnel summary metrics by claim_id."""
    if not claim_id:
        return None
    cid = str(claim_id)
    if cid in _mem_research and _mem_research[cid].get("funnel") is not None:
        return _mem_research[cid].get("funnel")

    try:
        with _sqlite_connection() as conn:
            row = conn.execute("SELECT funnel_json FROM claim_research WHERE claim_id = ?", (cid,)).fetchone()
            if row and row[0]:
                funnel_data = json.loads(row[0])
                entry = dict(_mem_research.get(cid) or {"claim_id": cid})
                entry["funnel"] = funnel_data
                _cache_put(_mem_research, cid, entry)
                return funnel_data
    except Exception as e:
        logger.warning(f"[Database] SQLite get_claim_research_funnel error: {type(e).__name__}: {e}")
    return None


# ─────────────────────────────────────────────────────────────────────────────
# CRASH-SAFE DURABLE JOB LEASING (SQLite-backed)
# ─────────────────────────────────────────────────────────────────────────────

def acquire_claim_lease(
    claim_id: str,
    worker_id: str,
    *,
    lease_ttl_seconds: float = 120.0,
    now_epoch: Optional[float] = None,
) -> bool:
    """Idempotently acquire or renew an exclusive SQLite lease for processing a claim."""
    import time as _time

    cid = str(claim_id)
    now_ts = _time.time() if now_epoch is None else float(now_epoch)
    expires_at = now_ts + max(1.0, float(lease_ttl_seconds))
    now_iso = datetime.utcnow().isoformat()
    try:
        with _sqlite_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT worker_id, lease_expires_at, attempt_count FROM claim_job_leases WHERE claim_id = ?",
                (cid,),
            ).fetchone()
            if existing is not None:
                cur_owner, cur_exp, cur_attempts = existing
                if cur_owner != worker_id and float(cur_exp) > now_ts:
                    conn.rollback()
                    return False
                next_attempts = int(cur_attempts) + (0 if cur_owner == worker_id else 1)
                conn.execute(
                    "UPDATE claim_job_leases SET worker_id = ?, lease_expires_at = ?, attempt_count = ?, updated_at = ? WHERE claim_id = ?",
                    (worker_id, expires_at, next_attempts, now_iso, cid),
                )
            else:
                conn.execute(
                    "INSERT INTO claim_job_leases (claim_id, worker_id, lease_expires_at, attempt_count, updated_at) VALUES (?, ?, ?, 1, ?)",
                    (cid, worker_id, expires_at, now_iso),
                )
            conn.commit()
            return True
    except Exception as e:
        logger.warning(f"[Database] acquire_claim_lease failed for {cid}: {type(e).__name__}: {e}")
        return False


def release_claim_lease(claim_id: str, worker_id: Optional[str] = None) -> bool:
    """Release an active claim lease on completion or clean failure."""
    cid = str(claim_id)
    try:
        with _sqlite_connection() as conn:
            if worker_id:
                cur = conn.execute(
                    "DELETE FROM claim_job_leases WHERE claim_id = ? AND worker_id = ?",
                    (cid, worker_id),
                )
            else:
                cur = conn.execute("DELETE FROM claim_job_leases WHERE claim_id = ?", (cid,))
            conn.commit()
            return bool(cur.rowcount)
    except Exception as e:
        logger.warning(f"[Database] release_claim_lease failed for {cid}: {type(e).__name__}: {e}")
        return False


def get_claim_lease(claim_id: str) -> Optional[Dict[str, Any]]:
    """Inspect active lease metadata for a claim."""
    cid = str(claim_id)
    try:
        with _sqlite_connection() as conn:
            row = conn.execute(
                "SELECT claim_id, worker_id, lease_expires_at, attempt_count, updated_at FROM claim_job_leases WHERE claim_id = ?",
                (cid,),
            ).fetchone()
            if not row:
                return None
            return {
                "claim_id": row[0],
                "worker_id": row[1],
                "lease_expires_at": float(row[2]),
                "attempt_count": int(row[3]),
                "updated_at": row[4],
            }
    except Exception as e:
        logger.warning(f"[Database] get_claim_lease failed for {cid}: {type(e).__name__}: {e}")
        return None


def recover_stale_jobs(*, now_epoch: Optional[float] = None) -> List[str]:
    """Reset interrupted `in_progress` claims whose leases have expired (or vanished) back to `pending`."""
    import time as _time

    now_ts = _time.time() if now_epoch is None else float(now_epoch)
    now_iso = datetime.utcnow().isoformat()
    recovered: List[str] = []
    try:
        with _sqlite_connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """
                SELECT c.id
                FROM claims c
                LEFT JOIN claim_job_leases l ON c.id = l.claim_id
                WHERE c.status = 'in_progress'
                  AND (l.lease_expires_at IS NULL OR l.lease_expires_at <= ?)
                """,
                (now_ts,),
            ).fetchall()
            for (cid,) in rows:
                conn.execute(
                    "UPDATE claims SET status = 'pending', updated_at = ? WHERE id = ? AND status = 'in_progress'",
                    (now_iso, cid),
                )
                conn.execute("DELETE FROM claim_job_leases WHERE claim_id = ?", (cid,))
                recovered.append(str(cid))
            conn.commit()
    except Exception as e:
        logger.warning(f"[Database] recover_stale_jobs failed: {type(e).__name__}: {e}")
        return []

    for cid in recovered:
        if cid in _mem_claims:
            _mem_claims[cid] = {**_mem_claims[cid], "status": "pending", "updated_at": now_iso}
        _invalidate_claim_cache(cid)
    return recovered
