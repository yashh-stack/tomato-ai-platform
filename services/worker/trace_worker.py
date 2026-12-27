from __future__ import annotations

import asyncio
import os
from typing import Any

import asyncpg
import orjson
import redis.asyncio as aioredis

STREAM_KEY = "tomato:traces"
DLQ_KEY = "tomato:traces:dlq"
GROUP_NAME = "tomato-workers"
CONSUMER_NAME = "worker-1"


class TraceWorker:
    """Async Redis Streams XREADGROUP consumer that batch-inserts traces into Postgres + DLQ."""

    def __init__(self, redis_client: Any, db_pool: Any = None, batch_size: int = 100) -> None:
        self._redis = redis_client
        self._db = db_pool
        self.batch_size = batch_size
        self._task: asyncio.Task[None] | None = None
        self._running = False
        self._group_ready = False
        self.persisted_count = 0

    async def ensure_group(self) -> None:
        if self._redis is None or self._group_ready:
            return
        try:
            await self._redis.xgroup_create(STREAM_KEY, GROUP_NAME, id="0", mkstream=True)
            self._group_ready = True
        except Exception as exc:
            if "BUSYGROUP" in str(exc):
                self._group_ready = True
            else:
                raise

    def start(self) -> None:
        if self._redis is None:
            return
        self._running = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self.run_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def process_once(self) -> int:
        if self._redis is None:
            return 0
        await self.ensure_group()
        entries = await self._redis.xreadgroup(
            GROUP_NAME,
            CONSUMER_NAME,
            {STREAM_KEY: ">"},
            count=self.batch_size,
            block=5000,
        )
        if not entries:
            return 0

        ack_ids: list[Any] = []
        rows: list[tuple[Any, ...]] = []
        raw_events: list[bytes] = []

        for _stream, messages in entries:
            for msg_id, fields in messages:
                ack_ids.append(msg_id)
                payload_bytes = fields.get(b"payload") or fields.get("payload")
                if not payload_bytes:
                    continue
                if isinstance(payload_bytes, str):
                    payload_bytes = payload_bytes.encode("utf-8")
                raw_events.append(payload_bytes)
                ev = orjson.loads(payload_bytes)
                rows.append(
                    (
                        ev["trace_id"],
                        ev.get("session_id"),
                        ev.get("team_id"),
                        ev.get("route", "/v1/chat/completions"),
                        ev.get("policy", "cheapest"),
                        ev.get("provider", "none"),
                        ev.get("model", "none"),
                        ev.get("ab_variant"),
                        bool(ev.get("shadow", False)),
                        int(ev.get("tokens_in", 0)),
                        int(ev.get("tokens_out", 0)),
                        int(ev.get("cost_micro_inr", 0)),
                        int(ev.get("saved_micro_inr", 0)),
                        float(ev.get("latency_ms", 0.0)),
                        float(ev.get("gateway_overhead_ms", 0.0)),
                        float(ev.get("embed_ms", 0.0)),
                        float(ev.get("upstream_ms", 0.0)),
                        float(ev.get("ttfb_ms", 0.0)),
                        bool(ev.get("cache_hit", False)),
                        bool(ev.get("fallback_used", False)),
                        list(ev.get("fallback_chain") or []),
                        int(ev.get("pii_redacted_count", 0)),
                        bool(ev.get("schema_repaired", False)),
                        bool(ev.get("guardrail_blocked", False)),
                        int(ev.get("status", 200)),
                        ev.get("error"),
                    )
                )

        if rows and self._db is not None:
            try:
                await self._db.executemany(
                    """
                    INSERT INTO traces (
                        trace_id, session_id, team_id, route, policy, provider, model,
                        ab_variant, shadow, tokens_in, tokens_out, cost_micro_inr,
                        saved_micro_inr, latency_ms, gateway_overhead_ms, embed_ms,
                        upstream_ms, ttfb_ms, cache_hit, fallback_used, fallback_chain,
                        pii_redacted_count, schema_repaired, guardrail_blocked, status, error
                    ) VALUES (
                        $1::uuid, $2, $3::uuid, $4, $5, $6, $7,
                        $8, $9, $10, $11, $12,
                        $13, $14, $15, $16,
                        $17, $18, $19, $20, $21,
                        $22, $23, $24, $25, $26
                    ) ON CONFLICT (trace_id) DO NOTHING
                    """,
                    rows,
                )
            except Exception as exc:
                for raw in raw_events:
                    await self._redis.xadd(DLQ_KEY, {"payload": raw, "error": str(exc)[:200]})

        if ack_ids:
            await self._redis.xack(STREAM_KEY, GROUP_NAME, *ack_ids)
            self.persisted_count += len(rows)
        return len(rows)

    async def run_loop(self) -> None:
        idle_sleep = 1.0
        while self._running:
            try:
                processed = await self.process_once()
                if processed > 0:
                    idle_sleep = 0.2
                else:
                    # Adaptive backoff on idle stream to avoid burning Redis command quotas
                    await asyncio.sleep(idle_sleep)
                    idle_sleep = min(10.0, idle_sleep * 1.5)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(5.0)


async def _standalone_main() -> None:
    redis_url = os.environ["REDIS_URL"]
    db_url = os.environ.get("DATABASE_URL", "")
    r = aioredis.from_url(redis_url, decode_responses=False)
    pool = await asyncpg.create_pool(db_url) if db_url else None
    worker = TraceWorker(r, pool)
    worker.start()
    try:
        while True:
            await asyncio.sleep(1)
    finally:
        await worker.stop()
        await r.aclose()
        if pool is not None:
            await pool.close()


if __name__ == "__main__":
    asyncio.run(_standalone_main())
