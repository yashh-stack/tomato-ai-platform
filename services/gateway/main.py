from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
import httpx
import orjson
import redis.asyncio as aioredis
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse, StreamingResponse

from services.gateway.auth import TeamStore, generate_api_key
from services.gateway.circuit_breaker import ProviderCircuitBreaker
from services.gateway.config import Settings, compute_cost_micro_inr, get_settings
from services.gateway.lua_scripts import BudgetEnforcer
from services.gateway.providers import (
    ProviderClient,
    UpstreamError,
    estimate_messages_tokens,
    estimate_tokens,
)
from services.gateway.router import (
    AllProvidersFailedError,
    backoff_with_jitter,
    execute_with_fallback,
    parse_chaos_provider,
    resolve_candidates,
    should_retry_or_fallback,
)
from services.gateway.schemas import (
    ChatCompletionRequest,
    EvalTeamRequest,
    EvalTeamResponse,
    ProvidersResponse,
    TeamRecord,
)


class AppState:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        redis_client: Any = None,
        db_pool: Any = None,
    ) -> None:
        self.settings = settings
        self.redis = redis_client
        self.db_pool = db_pool
        self.provider_client = ProviderClient(settings, transport=transport)
        self.team_store = TeamStore(db_pool=db_pool)
        self.budget = BudgetEnforcer(redis_client=redis_client)
        self.breakers: dict[str, ProviderCircuitBreaker] = {
            name: ProviderCircuitBreaker(
                provider=name,
                failure_threshold=settings.cb_failure_threshold,
                window_sec=settings.cb_window_sec,
                cooldown_sec=settings.cb_cooldown_sec,
                redis_client=redis_client,
            )
            for name in self.provider_client.available_providers()
        }
        self._ip_hits: dict[str, deque[float]] = defaultdict(deque)
        self._eval_daily_micro_inr: int = 0
        self._eval_day_bucket: int = int(time.time() // 86400)


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    redis_client: Any = None,
    db_pool: Any = None,
) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        r_client = redis_client
        d_pool = db_pool
        own_redis = False
        own_db = False

        if r_client is None and cfg.redis_url:
            r_client = aioredis.from_url(cfg.redis_url, decode_responses=False, max_connections=100)
            own_redis = True
        if d_pool is None and cfg.database_url:
            d_pool = await asyncpg.create_pool(cfg.database_url, min_size=2, max_size=15)
            own_db = True

        app.state.tomato = AppState(cfg, transport=transport, redis_client=r_client, db_pool=d_pool)
        try:
            yield
        finally:
            await app.state.tomato.provider_client.close()
            if own_redis and r_client is not None:
                await r_client.aclose()
            if own_db and d_pool is not None:
                await d_pool.close()

    app = FastAPI(title=cfg.app_name, default_response_class=ORJSONResponse, lifespan=lifespan)

    origins = [o.strip() for o in cfg.cors_allow_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _state(req: Request) -> AppState:
        return req.app.state.tomato

    async def _authenticate(req: Request, authorization: str | None) -> TeamRecord:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=401,
                detail={"error": {"message": "Missing Bearer API key", "type": "invalid_request_error", "code": "invalid_api_key"}},
            )
        raw_key = authorization[7:].strip()
        team = await _state(req).team_store.get_by_api_key(raw_key)
        if team is None:
            raise HTTPException(
                status_code=401,
                detail={"error": {"message": "Invalid API key", "type": "invalid_request_error", "code": "invalid_api_key"}},
            )
        return team

    @app.get("/api/health")
    async def health(req: Request, deep: bool = Query(default=False)) -> dict[str, Any]:
        st = _state(req)
        result: dict[str, Any] = {
            "status": "ok",
            "providers": {name: cb.snapshot() for name, cb in st.breakers.items()},
        }
        if deep:
            redis_ok = False
            db_ok = False
            if st.redis is not None:
                try:
                    redis_ok = bool(await st.redis.ping())
                except Exception:
                    redis_ok = False
            if st.db_pool is not None:
                try:
                    val = await st.db_pool.fetchval("SELECT 1")
                    db_ok = val == 1
                except Exception:
                    db_ok = False
            result["deep"] = {"redis": redis_ok, "postgres": db_ok}
        return result

    @app.get("/api/eval/providers", response_model=ProvidersResponse)
    async def eval_providers(req: Request) -> ProvidersResponse:
        st = _state(req)
        if not st.settings.enable_eval_hooks:
            raise HTTPException(status_code=404, detail="Eval hooks disabled")
        return ProvidersResponse(providers=st.provider_client.available_providers())

    @app.post("/api/eval/team", response_model=EvalTeamResponse)
    async def eval_create_team(req: Request, body: EvalTeamRequest) -> EvalTeamResponse:
        st = _state(req)
        if not st.settings.enable_eval_hooks:
            raise HTTPException(status_code=404, detail="Eval hooks disabled")

        # Per-IP rate limit
        client_ip = req.client.host if req.client else "unknown"
        now = time.monotonic()
        hits = st._ip_hits[client_ip]
        while hits and hits[0] < now - 60.0:
            hits.popleft()
        if len(hits) >= st.settings.eval_team_ip_rpm:
            raise HTTPException(status_code=429, detail="Eval team creation IP rate limit exceeded")
        hits.append(now)

        # Global daily eval budget cap
        day_bucket = int(time.time() // 86400)
        if day_bucket != st._eval_day_bucket:
            st._eval_day_bucket = day_bucket
            st._eval_daily_micro_inr = 0

        req_micro = int(body.budget_inr * 1_000_000)
        cap_micro = int(st.settings.global_eval_daily_cap_inr * 1_000_000)
        if st._eval_daily_micro_inr + req_micro > cap_micro:
            raise HTTPException(status_code=429, detail="Global daily eval budget cap reached")
        st._eval_daily_micro_inr += req_micro

        raw_key, prefix, key_hash = generate_api_key()
        team = TeamRecord(
            id=str(uuid.uuid4()),
            name=body.name or f"eval-{prefix}",
            api_key_hash=key_hash,
            key_prefix=prefix,
            rpm_limit=body.rpm,
            token_budget=body.token_budget,
            budget_micro_inr=req_micro,
            spent_micro_inr=0,
            routing_policy=body.routing_policy,
            blocked_topics=body.blocked_topics,
            is_eval_team=True,
        )
        await st.team_store.create_team(team)
        await st.budget.hydrate_team(team)

        return EvalTeamResponse(
            team_id=team.id,
            api_key=raw_key,
            key_prefix=prefix,
            rpm=team.rpm_limit,
            budget_inr=body.budget_inr,
            blocked_topics=team.blocked_topics,
            routing_policy=team.routing_policy,
        )

    @app.post("/v1/chat/completions")
    async def chat_completions(
        req: Request,
        body: ChatCompletionRequest,
        authorization: str | None = Header(default=None),
        x_tomato_chaos: str | None = Header(default=None),
    ) -> Any:
        t_start = time.perf_counter()
        st = _state(req)
        team = await _authenticate(req, authorization)

        payload = body.model_dump(exclude_none=True)
        candidates = resolve_candidates(body.model, team.routing_policy, st.provider_client)
        if not candidates:
            raise HTTPException(status_code=503, detail="No configured LLM providers available")

        # Estimate tokens & reserve budget atomically
        est_in = estimate_messages_tokens(payload["messages"])
        est_out = min(body.max_tokens or 256, 512)
        est_tokens = est_in + est_out
        est_cost_micro = compute_cost_micro_inr(candidates[0].model, est_in, est_out)
        minute_bucket = int(time.time() // 60)

        reservation = await st.budget.reserve(team, minute_bucket, est_cost_micro, est_tokens)
        if not reservation.allowed:
            headers = {"Retry-After": str(max(1, reservation.retry_after))} if reservation.reason == "rate_limit_exceeded" else {}
            return ORJSONResponse(
                status_code=429,
                headers=headers,
                content={
                    "error": {
                        "message": "Rate limit exceeded" if reservation.reason == "rate_limit_exceeded" else "Team INR/token quota exceeded",
                        "type": "rate_limit_error" if reservation.reason == "rate_limit_exceeded" else "insufficient_quota",
                        "code": reservation.reason,
                    }
                },
            )

        chaos_provider = parse_chaos_provider(x_tomato_chaos)

        if not body.stream:
            try:
                data, used_provider, used_model, upstream_ms, fallback_used, chain = await execute_with_fallback(
                    candidates,
                    st.provider_client,
                    st.breakers,
                    payload,
                    chaos_provider=chaos_provider,
                )
            except UpstreamError as err:
                await st.budget.reconcile(team.id, est_cost_micro, est_tokens, 0, 0)
                raise HTTPException(status_code=err.status_code, detail={"error": {"message": err.message, "type": "upstream_error"}}) from err
            except AllProvidersFailedError as err:
                # Refund full reservation on total failure (Patch 2)
                await st.budget.reconcile(team.id, est_cost_micro, est_tokens, 0, 0)
                raise HTTPException(
                    status_code=502,
                    detail={"error": {"message": f"All providers failed: {err}", "type": "upstream_error", "chain": err.chain}},
                ) from err

            usage = data.get("usage") or {}
            actual_in = int(usage.get("prompt_tokens") or est_in)
            actual_out = int(usage.get("completion_tokens") or estimate_tokens(str(data.get("choices", [{}])[0].get("message", {}).get("content", ""))))
            actual_cost_micro = compute_cost_micro_inr(used_model, actual_in, actual_out)
            await st.budget.reconcile(team.id, est_cost_micro, est_tokens, actual_cost_micro, actual_in + actual_out)

            total_ms = (time.perf_counter() - t_start) * 1000.0
            gw_ms = max(0.01, total_ms - upstream_ms)
            resp_headers = {
                "X-Tomato-Provider": used_provider,
                "X-Tomato-Model": used_model,
                "X-Tomato-Fallback-Used": str(fallback_used).lower(),
                "X-Gateway-Overhead-Ms": f"{gw_ms:.2f}",
                "Server-Timing": f"gw;dur={gw_ms:.2f}, embed;dur=0.00, upstream;dur={upstream_ms:.2f}",
            }
            return ORJSONResponse(content=data, headers=resp_headers)

        # SSE Streaming path with fallback before first byte + stream-end usage reconciliation
        async def sse_generator() -> AsyncIterator[bytes]:
            streamed_text: list[str] = []
            usage_in = est_in
            usage_out = 0
            used_model = candidates[0].model
            success = False

            for idx, cand in enumerate(candidates):
                cb = st.breakers[cand.provider]
                if chaos_provider == cand.provider:
                    await cb.record_failure(status_code=503, is_chaos=True)
                    continue
                if not await cb.allow_request():
                    continue

                used_model = cand.model
                try:
                    async for chunk in st.provider_client.stream_chat_completion(cand.provider, cand.model, payload):
                        success = True
                        # Inspect for usage chunk or text delta for fallback token estimator
                        text_chunk = chunk.decode("utf-8", "ignore")
                        for line in text_chunk.splitlines():
                            if line.startswith("data: ") and line != "data: [DONE]":
                                try:
                                    obj = orjson.loads(line[6:])
                                    if obj.get("usage"):
                                        usage_in = int(obj["usage"].get("prompt_tokens") or usage_in)
                                        usage_out = int(obj["usage"].get("completion_tokens") or usage_out)
                                    for ch in obj.get("choices") or []:
                                        delta_c = (ch.get("delta") or {}).get("content")
                                        if delta_c:
                                            streamed_text.append(delta_c)
                                except Exception:
                                    pass
                        yield chunk
                    await cb.record_success()
                    break
                except UpstreamError as err:
                    await cb.record_failure(status_code=err.status_code, is_timeout=err.is_timeout)
                    if success:
                        # Mid-stream failure: emit clean error SSE & terminate
                        yield f"data: {orjson.dumps({'error': {'message': err.message}}).decode('utf-8')}\n\n".encode("utf-8")
                        yield b"data: [DONE]\n\n"
                        break
                    if not should_retry_or_fallback(err):
                        yield f"data: {orjson.dumps({'error': {'message': err.message}}).decode('utf-8')}\n\n".encode("utf-8")
                        yield b"data: [DONE]\n\n"
                        break
                    await backoff_with_jitter(idx)

            if not success:
                await st.budget.reconcile(team.id, est_cost_micro, est_tokens, 0, 0)
                yield b'data: {"error":{"message":"All providers failed"}}\n\n'
                yield b"data: [DONE]\n\n"
                return

            # Deterministic token-estimator fallback if provider omitted usage chunk (Patch 7)
            if usage_out == 0:
                usage_out = estimate_tokens("".join(streamed_text))
            actual_cost = compute_cost_micro_inr(used_model, usage_in, usage_out)
            await st.budget.reconcile(team.id, est_cost_micro, est_tokens, actual_cost, usage_in + usage_out)

        gw_pre_ms = (time.perf_counter() - t_start) * 1000.0
        return StreamingResponse(
            sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Gateway-Overhead-Ms": f"{gw_pre_ms:.2f}",
                "Server-Timing": f"gw;dur={gw_pre_ms:.2f}, embed;dur=0.00",
            },
        )

    return app


app = create_app()
