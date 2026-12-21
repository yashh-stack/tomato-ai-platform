from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from typing import Any

from services.gateway.config import compute_cost_micro_inr
from services.gateway.providers import ProviderClient, estimate_tokens
from services.gateway.telemetry import TelemetryEmitter


def lexical_similarity(a: str, b: str) -> float:
    sa = set(a.lower().split())
    sb = set(b.lower().split())
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return round(len(sa & sb) / len(sa | sb), 4)


class ShadowRunner:
    """G3 Shadow Traffic runner: async post-response, skips Lua budget & cache writes."""

    def __init__(
        self,
        provider_client: ProviderClient,
        telemetry: TelemetryEmitter,
        daily_cap_inr: float = 50.0,
    ) -> None:
        self._client = provider_client
        self._telemetry = telemetry
        self._cap_micro = int(daily_cap_inr * 1_000_000)
        self._spent_micro = 0
        self._day_bucket = int(time.time() // 86400)
        self.comparisons: deque[dict[str, Any]] = deque(maxlen=200)
        self._tasks: set[asyncio.Task[None]] = set()

    def schedule(
        self,
        *,
        team_id: str,
        primary_provider: str,
        primary_model: str,
        primary_content: str,
        primary_latency_ms: float,
        primary_cost_micro: int,
        shadow_provider: str,
        shadow_model: str,
        payload: dict[str, Any],
    ) -> None:
        day = int(time.time() // 86400)
        if day != self._day_bucket:
            self._day_bucket = day
            self._spent_micro = 0
        if self._spent_micro >= self._cap_micro:
            return
        if shadow_provider not in self._client.providers:
            return

        task = asyncio.create_task(
            self._run_shadow(
                team_id=team_id,
                primary_provider=primary_provider,
                primary_model=primary_model,
                primary_content=primary_content,
                primary_latency_ms=primary_latency_ms,
                primary_cost_micro=primary_cost_micro,
                shadow_provider=shadow_provider,
                shadow_model=shadow_model,
                payload=payload,
            )
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_shadow(
        self,
        *,
        team_id: str,
        primary_provider: str,
        primary_model: str,
        primary_content: str,
        primary_latency_ms: float,
        primary_cost_micro: int,
        shadow_provider: str,
        shadow_model: str,
        payload: dict[str, Any],
    ) -> None:
        try:
            shadow_payload = dict(payload)
            shadow_payload["stream"] = False
            data, upstream_ms = await self._client.chat_completion(shadow_provider, shadow_model, shadow_payload)
            shadow_content = str((data.get("choices") or [{}])[0].get("message", {}).get("content", ""))
            usage = data.get("usage") or {}
            tok_in = int(usage.get("prompt_tokens") or 0)
            tok_out = int(usage.get("completion_tokens") or estimate_tokens(shadow_content))
            cost_micro = compute_cost_micro_inr(shadow_model, tok_in, tok_out)
            self._spent_micro += cost_micro

            sim = lexical_similarity(primary_content, shadow_content)
            comp = {
                "id": str(uuid.uuid4()),
                "team_id": team_id,
                "primary_model": primary_model,
                "shadow_model": shadow_model,
                "primary_latency_ms": round(primary_latency_ms, 2),
                "shadow_latency_ms": round(upstream_ms, 2),
                "cost_delta_micro_inr": cost_micro - primary_cost_micro,
                "similarity": sim,
            }
            self.comparisons.appendleft(comp)

            self._telemetry.emit_nowait(
                {
                    "trace_id": str(uuid.uuid4()),
                    "team_id": team_id,
                    "route": "/v1/chat/completions",
                    "policy": "shadow",
                    "provider": shadow_provider,
                    "model": shadow_model,
                    "shadow": True,
                    "tokens_in": tok_in,
                    "tokens_out": tok_out,
                    "cost_micro_inr": cost_micro,
                    "saved_micro_inr": 0,
                    "latency_ms": upstream_ms,
                    "gateway_overhead_ms": 0.0,
                    "embed_ms": 0.0,
                    "upstream_ms": upstream_ms,
                    "ttfb_ms": upstream_ms,
                    "cache_hit": False,
                    "fallback_used": False,
                    "fallback_chain": [],
                    "pii_redacted_count": 0,
                    "schema_repaired": False,
                    "guardrail_blocked": False,
                    "status": 200,
                    "error": None,
                }
            )
        except Exception:
            pass
