from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

import orjson


class TelemetryEmitter:
    """Non-blocking hot-path trace emitter using bounded asyncio.Queue -> Redis Streams XADD."""

    def __init__(self, redis_client: Any = None, max_queue: int = 10_000) -> None:
        self._redis = redis_client
        self._queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=max_queue)
        self.recent_traces: deque[dict[str, Any]] = deque(maxlen=500)
        self.dropped_count: int = 0
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._flush_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            # Drain remaining items synchronously on graceful shutdown
            while not self._queue.empty():
                item = self._queue.get_nowait()
                await self._xadd_safe(item)

    def emit_nowait(self, event: dict[str, Any]) -> None:
        """Fire-and-forget enqueue; sheds gracefully if queue is full, never blocks client."""
        self.recent_traces.appendleft(event)
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.dropped_count += 1

    async def _xadd_safe(self, event: dict[str, Any]) -> None:
        if self._redis is None:
            return
        try:
            await self._redis.xadd(
                "tomato:traces",
                {"payload": orjson.dumps(event)},
                maxlen=50_000,
                approximate=True,
            )
        except Exception:
            pass

    async def _flush_loop(self) -> None:
        while True:
            item = await self._queue.get()
            await self._xadd_safe(item)
