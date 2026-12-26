from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

from services.gateway.circuit_breaker import ProviderCircuitBreaker
from services.gateway.providers import ProviderClient, UpstreamError


@dataclass(frozen=True)
class RouteCandidate:
    provider: str
    model: str


POLICY_CHAINS: dict[str, list[tuple[str, str]]] = {
    "cheapest": [("groq", "fast"), ("gemini", "fast"), ("openrouter", "fast")],
    "fastest": [("groq", "fast"), ("gemini", "fast"), ("openrouter", "fast")],
    "best": [("groq", "best"), ("gemini", "best"), ("openrouter", "best")],
}


def resolve_candidates(
    requested_model: str,
    policy: str,
    provider_client: ProviderClient,
) -> list[RouteCandidate]:
    """Resolve explicit model or policy chain ('auto'/unknown -> policy)."""
    available = provider_client.providers
    candidates: list[RouteCandidate] = []

    # Check if caller requested a specific known model on a provider
    if requested_model and requested_model != "auto":
        for prov_name, spec in available.items():
            if requested_model in spec.models.values():
                candidates.append(RouteCandidate(prov_name, requested_model))

    chain = POLICY_CHAINS.get(policy, POLICY_CHAINS["cheapest"])
    for prov_name, tier in chain:
        if prov_name in available:
            model_id = available[prov_name].models[tier]
            cand = RouteCandidate(prov_name, model_id)
            if cand not in candidates:
                candidates.append(cand)

    return candidates


def parse_chaos_provider(header_val: str | None) -> str | None:
    if not header_val:
        return None
    for part in header_val.split(","):
        part = part.strip()
        if part.startswith("fail-provider="):
            return part.split("=", 1)[1].strip()
    return None


async def backoff_with_jitter(attempt: int, base_sec: float = 0.05, max_sec: float = 0.4) -> None:
    cap = min(max_sec, base_sec * (2**attempt))
    await asyncio.sleep(random.uniform(0.0, cap))


class AllProvidersFailedError(Exception):
    def __init__(self, errors: list[str], chain: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors
        self.chain = chain
        self.last_status = 502


def should_retry_or_fallback(err: UpstreamError) -> bool:
    return err.is_timeout or err.status_code in (402, 429) or err.status_code >= 500


async def execute_with_fallback(
    candidates: list[RouteCandidate],
    provider_client: ProviderClient,
    breakers: dict[str, ProviderCircuitBreaker],
    payload: dict,
    chaos_provider: str | None = None,
) -> tuple[dict, str, str, float, bool, list[str]]:
    """Execute non-streaming request across fallback chain with CB & chaos injection."""
    errors: list[str] = []
    tried_chain: list[str] = []
    fallback_used = False

    for idx, cand in enumerate(candidates):
        if idx > 0:
            fallback_used = True
        cb = breakers[cand.provider]

        # Single-request chaos bypasses CB failure poisoning
        if chaos_provider == cand.provider:
            tried_chain.append(f"{cand.provider}:chaos")
            errors.append(f"{cand.provider}: chaos injected failure")
            await cb.record_failure(status_code=503, is_chaos=True)
            continue

        if not await cb.allow_request():
            tried_chain.append(f"{cand.provider}:cb_open")
            errors.append(f"{cand.provider}: circuit open")
            continue

        tried_chain.append(cand.provider)
        try:
            data, upstream_ms = await provider_client.chat_completion(cand.provider, cand.model, payload)
            await cb.record_success()
            return data, cand.provider, cand.model, upstream_ms, fallback_used, tried_chain
        except UpstreamError as err:
            await cb.record_failure(status_code=err.status_code, is_timeout=err.is_timeout)
            errors.append(f"{cand.provider}({err.status_code}): {err.message[:120]}")
            if not should_retry_or_fallback(err):
                raise
            await backoff_with_jitter(idx)

    raise AllProvidersFailedError(errors, tried_chain)
