from __future__ import annotations

import asyncio
import time
from collections import deque
from enum import StrEnum
from typing import Any

import orjson


class CBState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class ProviderCircuitBreaker:
    """Async per-provider Circuit Breaker with sliding failure window & Redis snapshot mirror."""

    def __init__(
        self,
        provider: str,
        failure_threshold: int = 5,
        window_sec: float = 30.0,
        cooldown_sec: float = 30.0,
        redis_client: Any = None,
    ) -> None:
        self.provider = provider
        self.failure_threshold = failure_threshold
        self.window_sec = window_sec
        self.cooldown_sec = cooldown_sec
        self._redis = redis_client

        self._state = CBState.CLOSED
        self._failures: deque[float] = deque()
        self._opened_at: float = 0.0
        self._half_open_in_flight = False
        self._lock = asyncio.Lock()

    def set_redis(self, redis_client: Any) -> None:
        self._redis = redis_client

    @property
    def state(self) -> CBState:
        if self._state == CBState.OPEN and (time.monotonic() - self._opened_at) >= self.cooldown_sec:
            return CBState.HALF_OPEN
        return self._state

    async def allow_request(self) -> bool:
        async with self._lock:
            now = time.monotonic()
            if self._state == CBState.OPEN:
                if (now - self._opened_at) >= self.cooldown_sec:
                    self._state = CBState.HALF_OPEN
                    self._half_open_in_flight = False
                else:
                    return False

            if self._state == CBState.HALF_OPEN:
                if self._half_open_in_flight:
                    return False
                self._half_open_in_flight = True
                await self._mirror_snapshot()
                return True

            return True

    async def record_success(self) -> None:
        async with self._lock:
            changed = self._state != CBState.CLOSED
            self._state = CBState.CLOSED
            self._failures.clear()
            self._half_open_in_flight = False
            if changed:
                await self._mirror_snapshot()

    async def record_failure(self, *, status_code: int | None = None, is_timeout: bool = False, is_chaos: bool = False) -> None:
        """Trip CB ONLY on 429, 5xx, or timeout. Never trip on 400/404 or single-request chaos."""
        if is_chaos:
            return
        if not is_timeout and status_code is not None:
            if status_code != 429 and status_code < 500:
                return

        async with self._lock:
            now = time.monotonic()
            if self._state == CBState.HALF_OPEN:
                self._state = CBState.OPEN
                self._opened_at = now
                self._half_open_in_flight = False
                await self._mirror_snapshot()
                return

            self._failures.append(now)
            cutoff = now - self.window_sec
            while self._failures and self._failures[0] < cutoff:
                self._failures.popleft()

            if len(self._failures) >= self.failure_threshold:
                self._state = CBState.OPEN
                self._opened_at = now
                await self._mirror_snapshot()

    def snapshot(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "state": self.state.value,
            "recent_failures": len(self._failures),
            "cooldown_sec": self.cooldown_sec,
        }

    async def _mirror_snapshot(self) -> None:
        if self._redis is None:
            return
        try:
            await self._redis.set(
                f"tomato:cb:{self.provider}",
                orjson.dumps(self.snapshot()).decode("utf-8"),
                ex=300,
            )
        except Exception:
            # Never fail hot path on telemetry mirror error
            pass
