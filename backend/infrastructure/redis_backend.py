"""Opt-in Redis backends for distributed sliding-window rate limiting and durable claim queues.

Enabled only when `AEGIS_REDIS_URL` is explicitly configured; default local SQLite
and in-memory runtime paths remain unchanged when unset.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
import uuid

logger = logging.getLogger(__name__)

# Atomic per-(bucket, client_ip) sliding window using Redis server TIME so
# multiple API replicas enforce a single shared quota without clock skew.
SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local max_req = tonumber(ARGV[2])
local member = ARGV[3]
local override_now = tonumber(ARGV[4])
local now_ms
if override_now and override_now > 0 then
    now_ms = override_now
else
    local t = redis.call('TIME')
    now_ms = (tonumber(t[1]) * 1000) + math.floor(tonumber(t[2]) / 1000)
end
local cutoff = now_ms - window_ms
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local current = redis.call('ZCARD', key)
if current >= max_req then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_ms = window_ms
    if oldest and #oldest >= 2 then
        retry_ms = math.max(1, (tonumber(oldest[2]) + window_ms) - now_ms)
    end
    redis.call('PEXPIRE', key, window_ms)
    return {0, math.ceil(retry_ms / 1000)}
end
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, 0}
"""


def get_redis_url() -> Optional[str]:
    """Return configured AEGIS_REDIS_URL or None when Redis is disabled."""
    raw = os.getenv("AEGIS_REDIS_URL", "").strip()
    return raw or None


def create_redis_client(
    redis_url: Optional[str] = None,
    *,
    socket_timeout: float = 2.0,
    socket_connect_timeout: float = 2.0,
):
    """Create a Redis client configured with decode_responses=True and bounded timeouts."""
    import redis

    url = (redis_url or get_redis_url() or "").strip()
    if not url:
        raise ValueError("AEGIS_REDIS_URL is required to construct a Redis client")
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_timeout=socket_timeout,
        socket_connect_timeout=socket_connect_timeout,
    )


class RedisSlidingWindowRateLimiter:
    """Distributed cross-replica sliding-window rate limiter backed by a Redis Lua script."""

    def __init__(
        self,
        redis_client: Optional[Any] = None,
        *,
        redis_url: Optional[str] = None,
        max_requests: int = 120,
        window_seconds: float = 60.0,
        key_prefix: str = "aegis:rl",
        fail_open: bool = True,
    ) -> None:
        if max_requests <= 0 or window_seconds <= 0:
            raise ValueError("Rate limiter parameters must be strictly positive")
        self._client = redis_client if redis_client is not None else create_redis_client(redis_url)
        self.max_requests = int(max_requests)
        self.window_seconds = float(window_seconds)
        self.window_ms = max(1, int(round(self.window_seconds * 1000.0)))
        self.key_prefix = key_prefix.rstrip(":")
        self.fail_open = bool(fail_open)

    def _key(self, client_ip: str, bucket: str) -> str:
        safe_ip = (client_ip or "unknown")[:64]
        safe_bucket = (bucket or "default")[:32]
        return f"{self.key_prefix}:{safe_bucket}:{safe_ip}"

    def allow_or_raise(
        self,
        client_ip: str,
        bucket: str = "default",
        max_requests: Optional[int] = None,
        *,
        now_ms: Optional[int] = None,
    ) -> Tuple[bool, int]:
        """Atomically evaluate and record a request, propagating Redis transport errors."""
        limit = int(max_requests) if max_requests is not None else self.max_requests
        if limit <= 0:
            raise ValueError("max_requests must be strictly positive")
        member = f"{time.time_ns()}:{uuid.uuid4().hex[:8]}"
        override = int(now_ms) if now_ms is not None else 0
        raw = self._client.eval(
            SLIDING_WINDOW_LUA,
            1,
            self._key(client_ip, bucket),
            str(self.window_ms),
            str(limit),
            member,
            str(override),
        )
        allowed = bool(int(raw[0]))
        retry_after = max(0, int(raw[1])) if len(raw) > 1 else (0 if allowed else 1)
        if not allowed and retry_after == 0:
            retry_after = 1
        return allowed, retry_after

    def allow(
        self,
        client_ip: str,
        bucket: str = "default",
        max_requests: Optional[int] = None,
        *,
        now_ms: Optional[int] = None,
    ) -> Tuple[bool, int]:
        """Return (allowed, retry_after_seconds), honoring configured fail_open policy."""
        try:
            return self.allow_or_raise(client_ip, bucket=bucket, max_requests=max_requests, now_ms=now_ms)
        except Exception as exc:
            logger.warning(
                "[RedisRateLimiter] Redis evaluation failed (fail_open=%s): %s: %s",
                self.fail_open,
                type(exc).__name__,
                exc,
            )
            return (True, 0) if self.fail_open else (False, 1)

    def reset(self, client_ip: Optional[str] = None, bucket: Optional[str] = None) -> int:
        """Delete matching rate-limit keys via SCAN (never KEYS)."""
        if client_ip is not None and bucket is not None:
            return int(self._client.delete(self._key(client_ip, bucket)))
        pattern = f"{self.key_prefix}:*"
        deleted = 0
        for key in self._client.scan_iter(match=pattern):
            deleted += int(self._client.delete(key))
        return deleted


@dataclass(frozen=True)
class ClaimStreamMessage:
    """Single message delivered from the Redis Streams claim queue."""

    message_id: str
    claim_id: str
    payload: Dict[str, Any]
    enqueued_at: float


def _decode_stream_entry(message_id: Any, fields: Mapping[Any, Any]) -> ClaimStreamMessage:
    def _s(value: Any) -> str:
        return value.decode("utf-8") if isinstance(value, (bytes, bytearray)) else str(value)

    norm = {_s(k): _s(v) for k, v in fields.items()}
    raw_payload = norm.get("payload", "{}")
    try:
        parsed_payload = json.loads(raw_payload) if raw_payload else {}
    except json.JSONDecodeError:
        parsed_payload = {}
    if not isinstance(parsed_payload, dict):
        parsed_payload = {}
    try:
        enqueued_at = float(norm.get("enqueued_at", "0"))
    except ValueError:
        enqueued_at = 0.0
    return ClaimStreamMessage(
        message_id=_s(message_id),
        claim_id=norm.get("claim_id", ""),
        payload=parsed_payload,
        enqueued_at=enqueued_at,
    )


class RedisClaimStreamQueue:
    """Crash-safe Redis Streams claim queue with consumer groups and XAUTOCLAIM recovery."""

    def __init__(
        self,
        redis_client: Optional[Any] = None,
        *,
        redis_url: Optional[str] = None,
        stream_name: str = "aegis:claims:stream",
        group_name: str = "aegis-workers",
        dedup_ttl_seconds: int = 86400,
    ) -> None:
        self._client = redis_client if redis_client is not None else create_redis_client(redis_url)
        self.stream_name = stream_name
        self.group_name = group_name
        self.dedup_ttl_seconds = max(1, int(dedup_ttl_seconds))

    def _dedup_key(self, claim_id: str) -> str:
        return f"{self.stream_name}:dedup:{claim_id}"

    def ensure_group(self) -> None:
        """Create the consumer group and stream idempotently."""
        try:
            self._client.xgroup_create(self.stream_name, self.group_name, id="0", mkstream=True)
        except Exception as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def enqueue(
        self,
        claim_id: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        idempotent: bool = True,
    ) -> Optional[str]:
        """Enqueue a claim onto the stream, skipping duplicate claim_ids when idempotent=True."""
        cid = str(claim_id).strip()
        if not cid:
            raise ValueError("claim_id must be non-empty")
        dedup_key = self._dedup_key(cid)
        if idempotent:
            acquired = self._client.set(dedup_key, "1", nx=True, ex=self.dedup_ttl_seconds)
            if not acquired:
                return None

        fields = {
            "claim_id": cid,
            "payload": json.dumps(payload or {}, sort_keys=True),
            "enqueued_at": f"{time.time():.6f}",
        }
        try:
            msg_id = self._client.xadd(self.stream_name, fields)
        except Exception:
            if idempotent:
                try:
                    self._client.delete(dedup_key)
                except Exception:
                    pass
            raise
        return msg_id.decode("utf-8") if isinstance(msg_id, (bytes, bytearray)) else str(msg_id)

    def read_batch(
        self,
        consumer_name: str,
        *,
        count: int = 1,
        block_ms: Optional[int] = None,
    ) -> List[ClaimStreamMessage]:
        """Read undelivered messages for consumer_name inside the configured consumer group."""
        self.ensure_group()
        response = self._client.xreadgroup(
            self.group_name,
            consumer_name,
            {self.stream_name: ">"},
            count=max(1, int(count)),
            block=block_ms,
        )
        messages: List[ClaimStreamMessage] = []
        for _stream, entries in response or []:
            for entry_id, fields in entries:
                messages.append(_decode_stream_entry(entry_id, fields))
        return messages

    def ack(self, message_id: str) -> int:
        """Acknowledge processed stream message ID."""
        return int(self._client.xack(self.stream_name, self.group_name, message_id))

    def reclaim_stale(
        self,
        consumer_name: str,
        *,
        min_idle_ms: int = 60000,
        count: int = 10,
        start_id: str = "0-0",
    ) -> List[ClaimStreamMessage]:
        """Claim unacknowledged stale entries left behind by crashed workers via XAUTOCLAIM."""
        self.ensure_group()
        result = self._client.xautoclaim(
            self.stream_name,
            self.group_name,
            consumer_name,
            min_idle_time=max(0, int(min_idle_ms)),
            start_id=start_id,
            count=max(1, int(count)),
        )
        raw_entries = result[1] if len(result) >= 2 else []
        messages: List[ClaimStreamMessage] = []
        for entry_id, fields in raw_entries:
            if fields:
                messages.append(_decode_stream_entry(entry_id, fields))
        return messages

    def pending_summary(self) -> Dict[str, Any]:
        """Return XPENDING summary for consumer-group lag and recovery visibility."""
        self.ensure_group()
        raw = self._client.xpending(self.stream_name, self.group_name)
        if isinstance(raw, dict):
            consumers = raw.get("consumers") or []
            return {
                "pending": int(raw.get("pending", 0)),
                "min_id": raw.get("min"),
                "max_id": raw.get("max"),
                "consumers": consumers,
            }
        if isinstance(raw, (list, tuple)) and len(raw) >= 4:
            return {
                "pending": int(raw[0]),
                "min_id": raw[1],
                "max_id": raw[2],
                "consumers": raw[3] or [],
            }
        return {"pending": 0, "min_id": None, "max_id": None, "consumers": []}

    def clear_dedup(self, claim_id: str) -> bool:
        """Remove idempotency marker to allow explicit manual re-enqueue."""
        return bool(self._client.delete(self._dedup_key(str(claim_id).strip())))
