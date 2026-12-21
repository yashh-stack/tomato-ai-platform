from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import orjson

from services.gateway.config import Settings


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    base_url: str
    api_key: str
    models: dict[str, str]  # tier ('fast', 'best') -> model_id


class UpstreamError(Exception):
    def __init__(self, provider: str, status_code: int, message: str, is_timeout: bool = False) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.message = message
        self.is_timeout = is_timeout


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def estimate_messages_tokens(messages: list[dict[str, Any]]) -> int:
    total_chars = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total_chars += len(content)
        elif isinstance(content, list):
            total_chars += len(orjson.dumps(content))
        if msg.get("tool_calls"):
            total_chars += len(orjson.dumps(msg["tool_calls"]))
    return max(1, total_chars // 4)


class ProviderClient:
    """Pooled async HTTPX client for OpenAI-compatible LLM providers (Groq, Gemini, OpenRouter)."""

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.stream_timeout = httpx.Timeout(
            connect=settings.connect_timeout_sec,
            read=settings.ttfb_timeout_sec,
            write=10.0,
            pool=5.0,
        )
        self.non_stream_timeout = httpx.Timeout(
            connect=settings.connect_timeout_sec,
            read=settings.non_stream_timeout_sec,
            write=10.0,
            pool=5.0,
        )
        limits = httpx.Limits(max_connections=200, max_keepalive_connections=50)
        self.client = httpx.AsyncClient(limits=limits, transport=transport)

        self.providers: dict[str, ProviderSpec] = {}
        if settings.groq_api_key or transport is not None:
            self.providers["groq"] = ProviderSpec(
                name="groq",
                base_url=settings.groq_base_url.rstrip("/"),
                api_key=settings.groq_api_key or "test-groq-key",
                models={
                    "fast": "llama-3.1-8b-instant",
                    "best": "llama-3.3-70b-versatile",
                },
            )
        if settings.gemini_api_key or transport is not None:
            self.providers["gemini"] = ProviderSpec(
                name="gemini",
                base_url=settings.gemini_base_url.rstrip("/"),
                api_key=settings.gemini_api_key or "test-gemini-key",
                models={
                    "fast": "gemini-2.5-flash",
                    "best": "gemini-2.5-flash",
                },
            )
        if settings.openrouter_api_key:
            self.providers["openrouter"] = ProviderSpec(
                name="openrouter",
                base_url=settings.openrouter_base_url.rstrip("/"),
                api_key=settings.openrouter_api_key,
                models={
                    "fast": "meta-llama/llama-3.1-8b-instruct",
                    "best": "meta-llama/llama-3.3-70b-instruct",
                },
            )

    def available_providers(self) -> list[str]:
        return list(self.providers.keys())

    async def close(self) -> None:
        await self.client.aclose()

    def _build_payload(self, model: str, payload: dict[str, Any], stream: bool) -> dict[str, Any]:
        req = dict(payload)
        req["model"] = model
        req["stream"] = stream
        if stream:
            opts = dict(req.get("stream_options") or {})
            opts["include_usage"] = True
            req["stream_options"] = opts
        else:
            req.pop("stream_options", None)
        return req

    async def chat_completion(self, provider_name: str, model: str, payload: dict[str, Any]) -> tuple[dict[str, Any], float]:
        spec = self.providers[provider_name]
        url = f"{spec.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {spec.api_key}",
            "Content-Type": "application/json",
        }
        body = orjson.dumps(self._build_payload(model, payload, stream=False))
        t0 = time.perf_counter()
        try:
            resp = await self.client.post(url, content=body, headers=headers, timeout=self.non_stream_timeout)
        except httpx.TimeoutException as exc:
            raise UpstreamError(provider_name, 504, f"Upstream timeout: {exc}", is_timeout=True) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(provider_name, 502, f"Upstream transport error: {exc}") from exc

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if resp.status_code >= 400:
            raise UpstreamError(provider_name, resp.status_code, resp.text[:400])

        return orjson.loads(resp.content), elapsed_ms

    async def stream_chat_completion(
        self,
        provider_name: str,
        model: str,
        payload: dict[str, Any],
    ) -> AsyncIterator[bytes]:
        spec = self.providers[provider_name]
        url = f"{spec.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {spec.api_key}",
            "Content-Type": "application/json",
        }
        body = orjson.dumps(self._build_payload(model, payload, stream=True))
        try:
            async with self.client.stream("POST", url, content=body, headers=headers, timeout=self.stream_timeout) as resp:
                if resp.status_code >= 400:
                    err_body = await resp.aread()
                    raise UpstreamError(provider_name, resp.status_code, err_body.decode("utf-8", "ignore")[:400])
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    yield (line + "\n\n").encode("utf-8")
        except httpx.TimeoutException as exc:
            raise UpstreamError(provider_name, 504, f"Upstream stream timeout: {exc}", is_timeout=True) from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(provider_name, 502, f"Upstream stream transport error: {exc}") from exc
