"""Unit and opt-in live Docker tests for Alembic migrations, Redis Streams, and rate limiting."""

from __future__ import annotations

import importlib.util
import math
import os
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple

from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest

from backend.api.rate_limit import BoundedIPRateLimiter
from backend.infrastructure.redis_backend import (
    SLIDING_WINDOW_LUA,
    RedisClaimStreamQueue,
    RedisSlidingWindowRateLimiter,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = REPO_ROOT / "migrations" / "versions" / "0001_initial_pgvector.py"

EXPECTED_TABLES = (
    "claims",
    "evidence",
    "claim_research",
    "investigation_reports",
    "active_signals",
    "verified_threats",
    "deployed_measures",
    "passage_embeddings",
    "claim_job_leases",
)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeRedis:
    """Minimal in-memory stand-in matching Redis Lua sliding-window & Streams contracts."""

    def __init__(self) -> None:
        self.zsets: Dict[str, List[Tuple[float, str]]] = {}
        self.kv: Dict[str, str] = {}
        self.streams: Dict[str, List[Tuple[str, Dict[str, str]]]] = {}
        self.groups: Dict[Tuple[str, str], int] = {}
        self.pending: Dict[Tuple[str, str], Dict[str, Dict[str, Any]]] = {}
        self._seq = 0
        self.fail_next_eval = False
        self.fail_next_xadd = False
        self.last_eval_script = ""

    def eval(self, script: str, numkeys: int, *keys_and_args: str):
        self.last_eval_script = script
        if self.fail_next_eval:
            self.fail_next_eval = False
            raise ConnectionError("Simulated Redis outage")
        assert numkeys == 1
        key, window_ms_s, max_req_s, member, override_now_s = keys_and_args
        window_ms = int(window_ms_s)
        max_req = int(max_req_s)
        override_now = int(override_now_s)
        now_ms = override_now if override_now > 0 else int(time.time() * 1000)
        cutoff = now_ms - window_ms
        entries = [(score, mem) for score, mem in self.zsets.get(key, []) if score > cutoff]
        entries.sort(key=lambda item: item[0])
        if len(entries) >= max_req:
            retry_ms = max(1, (entries[0][0] + window_ms) - now_ms)
            self.zsets[key] = entries
            return [0, int(math.ceil(retry_ms / 1000.0))]
        entries.append((float(now_ms), member))
        self.zsets[key] = entries
        return [1, 0]

    def scan_iter(self, match: str = "*"):
        prefix = match.rstrip("*")
        return [k for k in list(self.zsets) if k.startswith(prefix)]

    def delete(self, key: str) -> int:
        existed = 0
        if key in self.zsets:
            del self.zsets[key]
            existed = 1
        if key in self.kv:
            del self.kv[key]
            existed = 1
        return existed

    def set(self, key: str, value: str, *, nx: bool = False, ex: Optional[int] = None) -> bool:
        del ex
        if nx and key in self.kv:
            return False
        self.kv[key] = value
        return True

    def xgroup_create(self, stream: str, group: str, id: str = "0", mkstream: bool = False) -> None:
        del id
        if (stream, group) in self.groups:
            raise RuntimeError("BUSYGROUP Consumer Group name already exists")
        if mkstream:
            self.streams.setdefault(stream, [])
        self.groups[(stream, group)] = 0
        self.pending[(stream, group)] = {}

    def xadd(self, stream: str, fields: Dict[str, str]) -> str:
        if self.fail_next_xadd:
            self.fail_next_xadd = False
            raise ConnectionError("Simulated XADD failure")
        self._seq += 1
        msg_id = f"{int(time.time() * 1000)}-{self._seq}"
        self.streams.setdefault(stream, []).append((msg_id, dict(fields)))
        return msg_id

    def xreadgroup(
        self,
        group: str,
        consumer: str,
        streams: Dict[str, str],
        *,
        count: int = 1,
        block: Optional[int] = None,
    ):
        del block
        stream_name = next(iter(streams))
        cursor = self.groups[(stream_name, group)]
        entries = self.streams.get(stream_name, [])
        batch = entries[cursor : cursor + count]
        self.groups[(stream_name, group)] = cursor + len(batch)
        now_ms = time.time() * 1000.0
        for msg_id, fields in batch:
            self.pending[(stream_name, group)][msg_id] = {
                "consumer": consumer,
                "delivered_ms": now_ms,
                "fields": fields,
            }
        return [(stream_name, batch)] if batch else []

    def xack(self, stream: str, group: str, message_id: str) -> int:
        return 1 if self.pending[(stream, group)].pop(message_id, None) is not None else 0

    def xautoclaim(
        self,
        stream: str,
        group: str,
        consumer: str,
        *,
        min_idle_time: int,
        start_id: str = "0-0",
        count: int = 10,
    ):
        del start_id
        now_ms = time.time() * 1000.0
        reclaimed: List[Tuple[str, Dict[str, str]]] = []
        for msg_id, info in list(self.pending[(stream, group)].items()):
            if (now_ms - info["delivered_ms"]) >= min_idle_time:
                info["consumer"] = consumer
                info["delivered_ms"] = now_ms
                reclaimed.append((msg_id, info["fields"]))
                if len(reclaimed) >= count:
                    break
        return ("0-0", reclaimed, [])

    def xpending(self, stream: str, group: str) -> Dict[str, Any]:
        pend = self.pending[(stream, group)]
        ids = sorted(pend.keys())
        by_consumer: Dict[str, int] = {}
        for info in pend.values():
            by_consumer[info["consumer"]] = by_consumer.get(info["consumer"], 0) + 1
        return {
            "pending": len(ids),
            "min": ids[0] if ids else None,
            "max": ids[-1] if ids else None,
            "consumers": [{"name": k, "pending": v} for k, v in sorted(by_consumer.items())],
        }


# ── Alembic Offline Contract Tests ────────────────────────────────────────────

def test_alembic_single_head_and_no_hardcoded_secrets():
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    scripts = ScriptDirectory.from_config(cfg)
    assert scripts.get_heads() == ["0001_initial_pgvector"]

    rev = scripts.get_revision("0001_initial_pgvector")
    assert rev is not None
    assert rev.down_revision is None

    ini_text = (REPO_ROOT / "alembic.ini").read_text(encoding="utf-8")
    assert "password" not in ini_text.lower() or "never" in ini_text.lower()
    assert cfg.get_main_option("sqlalchemy.url") in ("", None)


def test_alembic_initial_migration_matches_schema_contract():
    mig = _load_module("aegis_mig_0001", MIGRATION_PATH)
    joined_up = "\n".join(mig.UPGRADE_STATEMENTS)
    joined_down = "\n".join(mig.DOWNGRADE_STATEMENTS)

    for table in EXPECTED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in joined_up
        assert f"DROP TABLE IF EXISTS {table}" in joined_down

    assert "CREATE EXTENSION IF NOT EXISTS vector" in joined_up
    assert "vector(384)" in joined_up
    assert "idx_passage_embeddings_hnsw" in joined_up
    assert "USING hnsw (embedding vector_cosine_ops)" in joined_up
    assert "idx_claim_leases_expiry" in joined_up
    assert callable(mig.upgrade) and callable(mig.downgrade)


def test_migrations_env_dsn_resolution_order():
    env_src = (REPO_ROOT / "migrations" / "env.py").read_text(encoding="utf-8")
    assert "AEGIS_POSTGRES_DSN" in env_src
    assert "DATABASE_URL" in env_src
    assert "AEGIS_PGVECTOR_DSN" in env_src

    # Import only the pure helper logic without running Alembic context at import time
    ns: Dict[str, Any] = {}
    helper_block = env_src.split("def resolve_database_url")[1].split("def run_migrations_offline")[0]
    exec("import os\nfrom typing import Mapping, Optional\ndef resolve_database_url" + helper_block, ns)
    resolve = ns["resolve_database_url"]

    assert resolve({"AEGIS_POSTGRES_DSN": "postgres://u:p@h/db"}) == "postgresql://u:p@h/db"
    assert resolve({"DATABASE_URL": "postgresql://u:p@h/db2"}) == "postgresql://u:p@h/db2"
    assert resolve({"AEGIS_PGVECTOR_DSN": "postgresql://u:p@h/db3"}) == "postgresql://u:p@h/db3"
    with pytest.raises(RuntimeError, match="PostgreSQL DSN not configured"):
        resolve({})


# ── Redis Rate Limiter & Streams Unit Contract Tests ──────────────────────────

def test_redis_sliding_window_lua_and_shared_quota():
    fake = _FakeRedis()
    for cmd in ("ZREMRANGEBYSCORE", "ZCARD", "ZADD", "PEXPIRE", "TIME"):
        assert cmd in SLIDING_WINDOW_LUA

    lim_a = RedisSlidingWindowRateLimiter(fake, max_requests=4, window_seconds=10.0)
    lim_b = RedisSlidingWindowRateLimiter(fake, max_requests=4, window_seconds=10.0)

    results = [
        lim_a.allow("198.51.100.7", bucket="api", now_ms=10_000)[0],
        lim_b.allow("198.51.100.7", bucket="api", now_ms=11_000)[0],
        lim_a.allow("198.51.100.7", bucket="api", now_ms=12_000)[0],
        lim_b.allow("198.51.100.7", bucket="api", now_ms=13_000)[0],
    ]
    assert results == [True, True, True, True]

    allowed, retry_after = lim_a.allow("198.51.100.7", bucket="api", now_ms=14_000)
    assert allowed is False
    assert retry_after == 6

    # After oldest entry slides past the 10s window, request succeeds again
    allowed_after, retry_zero = lim_b.allow("198.51.100.7", bucket="api", now_ms=20_001)
    assert allowed_after is True
    assert retry_zero == 0

    # Fail-open vs fail-closed behavior
    fake.fail_next_eval = True
    assert lim_a.allow("198.51.100.7", bucket="api") == (True, 0)
    lim_closed = RedisSlidingWindowRateLimiter(fake, max_requests=4, window_seconds=10.0, fail_open=False)
    fake.fail_next_eval = True
    assert lim_closed.allow("198.51.100.7", bucket="api") == (False, 1)
    assert lim_a.reset() == 1


def test_redis_claim_stream_queue_idempotency_and_crash_recovery():
    fake = _FakeRedis()
    queue = RedisClaimStreamQueue(fake, stream_name="test:claims", group_name="workers")

    queue.ensure_group()
    queue.ensure_group()  # BUSYGROUP must be swallowed idempotently

    id1 = queue.enqueue("claim-1", {"text": "alpha"})
    id1_dup = queue.enqueue("claim-1", {"text": "alpha"})
    id2 = queue.enqueue("claim-2", {"text": "beta"})
    assert id1 is not None and id2 is not None
    assert id1_dup is None

    # Failed XADD must roll back dedup key so retry succeeds
    fake.fail_next_xadd = True
    with pytest.raises(ConnectionError):
        queue.enqueue("claim-3", {"text": "gamma"})
    id3 = queue.enqueue("claim-3", {"text": "gamma"})
    assert id3 is not None

    # Worker-1 reads claim-1 and "crashes" without XACK
    read_w1 = queue.read_batch("worker-1", count=1)
    assert len(read_w1) == 1 and read_w1[0].claim_id == "claim-1"
    assert queue.pending_summary()["pending"] == 1

    # Worker-2 reclaims stale entry via XAUTOCLAIM and acks it
    time.sleep(0.02)
    reclaimed = queue.reclaim_stale("worker-2", min_idle_ms=10, count=5)
    assert len(reclaimed) == 1 and reclaimed[0].claim_id == "claim-1"
    assert queue.ack(reclaimed[0].message_id) == 1

    remaining = queue.read_batch("worker-2", count=5)
    assert [m.claim_id for m in remaining] == ["claim-2", "claim-3"]
    for msg in remaining:
        assert queue.ack(msg.message_id) == 1

    assert queue.pending_summary()["pending"] == 0
    assert queue.clear_dedup("claim-1") is True


def test_bounded_rate_limiter_opt_in_redis_fallback(monkeypatch):
    # Pure in-memory default unaffected when AEGIS_REDIS_URL unset
    monkeypatch.delenv("AEGIS_REDIS_URL", raising=False)
    local = BoundedIPRateLimiter(max_requests=2, window_seconds=60.0, use_env_redis=True)
    assert local.allow("203.0.113.5", bucket="api") == (True, 0)
    assert local.allow("203.0.113.5", bucket="api") == (True, 0)
    assert local.allow("203.0.113.5", bucket="api")[0] is False

    # When Redis fails and fail_open=True, falls back to local bounded limiter
    fake = _FakeRedis()
    fake.fail_next_eval = True
    monkeypatch.setenv("AEGIS_REDIS_URL", "redis://unused:6379/0")
    monkeypatch.setenv("AEGIS_RATE_LIMIT_FAIL_OPEN", "true")
    env_lim = BoundedIPRateLimiter(max_requests=1, window_seconds=60.0, use_env_redis=True)
    env_lim._redis_url_cached = "redis://unused:6379/0"
    env_lim._redis_fail_open_cached = True
    env_lim._redis_limiter = RedisSlidingWindowRateLimiter(fake, max_requests=1, window_seconds=60.0)
    assert env_lim.allow("203.0.113.9", bucket="api") == (True, 0)
    fake.fail_next_eval = True
    assert env_lim.allow("203.0.113.9", bucket="api")[0] is False


# ── Opt-in Live Docker Integration Tests (skipped in offline CI) ──────────────

@pytest.mark.skipif(not os.getenv("AEGIS_TEST_POSTGRES_DSN"), reason="AEGIS_TEST_POSTGRES_DSN not set")
def test_live_alembic_roundtrip():
    import psycopg2
    from alembic import command

    dsn = os.environ["AEGIS_TEST_POSTGRES_DSN"]
    os.environ["AEGIS_POSTGRES_DSN"] = dsn
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    command.upgrade(cfg, "head")
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        tables = {r[0] for r in cur.fetchall()}
        for table in EXPECTED_TABLES:
            assert table in tables
        cur.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'passage_embeddings'")
        assert "idx_passage_embeddings_hnsw" in {r[0] for r in cur.fetchall()}
    command.downgrade(cfg, "base")
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        remaining = {r[0] for r in cur.fetchall()} - {"alembic_version"}
        assert remaining == set()
    command.upgrade(cfg, "head")


@pytest.mark.skipif(not os.getenv("AEGIS_TEST_REDIS_URL"), reason="AEGIS_TEST_REDIS_URL not set")
def test_live_redis_distributed_rate_limit_and_streams():
    import redis

    client = redis.Redis.from_url(os.environ["AEGIS_TEST_REDIS_URL"], decode_responses=True)
    prefix = f"aegis:test_rl:{int(time.time() * 1000)}"
    lim_a = RedisSlidingWindowRateLimiter(client, max_requests=20, window_seconds=60.0, key_prefix=prefix, fail_open=False)
    lim_b = RedisSlidingWindowRateLimiter(client, max_requests=20, window_seconds=60.0, key_prefix=prefix, fail_open=False)
    allowed = 0
    denied = 0
    try:
        for i in range(35):
            ok, _ = (lim_a if i % 2 == 0 else lim_b).allow_or_raise("203.0.113.42", bucket="api")
            if ok:
                allowed += 1
            else:
                denied += 1
        assert (allowed, denied) == (20, 15)
    finally:
        lim_a.reset()

    stream = f"aegis:test_stream:{int(time.time() * 1000)}"
    q = RedisClaimStreamQueue(client, stream_name=stream, group_name="test-workers")
    try:
        assert q.enqueue("c1") is not None
        assert q.enqueue("c2") is not None
        assert q.enqueue("c3") is not None
        w1 = q.read_batch("worker-1", count=1)
        assert len(w1) == 1
        time.sleep(0.08)
        reclaimed = q.reclaim_stale("worker-2", min_idle_ms=50, count=5)
        assert [m.claim_id for m in reclaimed] == [w1[0].claim_id]
        q.ack(reclaimed[0].message_id)
        for msg in q.read_batch("worker-2", count=5):
            q.ack(msg.message_id)
        assert q.pending_summary()["pending"] == 0
    finally:
        client.delete(stream, f"{stream}:dedup:c1", f"{stream}:dedup:c2", f"{stream}:dedup:c3")
