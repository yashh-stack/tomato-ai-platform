from __future__ import annotations

import hmac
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

from services.agent.refund_agent import RefundAgentService
from services.evals.registry import PromptRegistry
from services.evals.runner import EvalItem, EvalRunner
from services.gateway.ab_router import compute_ab_z_test, select_ab_variant
from services.gateway.auth import TeamStore, generate_api_key
from services.gateway.cache import (
    SemanticCache,
    canonical_query_text,
    compute_response_format_hash,
    is_cache_eligible,
)
from services.gateway.circuit_breaker import ProviderCircuitBreaker
from services.gateway.config import Settings, compute_cost_micro_inr, get_settings
from services.gateway.embeddings import LocalEmbedder
from services.gateway.guardrails import (
    check_blocked_topics,
    redact_messages,
    redact_pii,
    validate_json_schema_output,
)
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
from services.gateway.shadow import ShadowRunner
from services.gateway.telemetry import TelemetryEmitter
from services.mcp import server as mcp_server
from services.worker.trace_worker import TraceWorker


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
        self.embedder = LocalEmbedder(model_name=settings.embedding_model)
        self.cache = SemanticCache(
            redis_client=redis_client,
            db_pool=db_pool,
            embedder=self.embedder,
            threshold=settings.semantic_cache_threshold,
            ttl_seconds=settings.semantic_cache_ttl_seconds,
        )
        self.telemetry = TelemetryEmitter(redis_client=redis_client)
        self.worker = TraceWorker(redis_client=redis_client, db_pool=db_pool)
        self.prompt_registry = PromptRegistry(redis_client=redis_client, db_pool=db_pool, ttl_sec=30.0)
        self.eval_runner = EvalRunner(registry=self.prompt_registry)
        self.refund_agent = RefundAgentService(embedder=self.embedder)
        self.shadow_runner = ShadowRunner(
            provider_client=self.provider_client,
            telemetry=self.telemetry,
            daily_cap_inr=settings.shadow_daily_cap_inr,
        )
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
            r_client = aioredis.from_url(cfg.redis_url, decode_responses=False, max_connections=15)
            own_redis = True
        if d_pool is None and cfg.database_url:
            d_pool = await asyncpg.create_pool(cfg.database_url, min_size=2, max_size=15)
            own_db = True

        st = AppState(cfg, transport=transport, redis_client=r_client, db_pool=d_pool)
        app.state.tomato = st
        mcp_server.bind_state(st)
        st.telemetry.start()
        st.worker.start()
        try:
            yield
        finally:
            await st.telemetry.stop()
            await st.worker.stop()
            await st.provider_client.close()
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

    def _require_admin(req: Request, authorization: str | None) -> None:
        st = _state(req)
        if not st.settings.require_admin_auth:
            return
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=401,
                detail={"error": {"message": "Missing admin Bearer token", "type": "authentication_error", "code": "admin_auth_required"}},
            )
        token = authorization[7:].strip()
        if not hmac.compare_digest(token, st.settings.admin_secret_token):
            raise HTTPException(
                status_code=401,
                detail={"error": {"message": "Invalid admin Bearer token", "type": "authentication_error", "code": "invalid_admin_token"}},
            )

    @app.get("/health")
    @app.get("/api/health")
    async def health(req: Request, deep: bool = Query(default=False)) -> dict[str, Any]:
        st = _state(req)
        result: dict[str, Any] = {
            "status": "ok",
            "redis_mode": st.budget.mode,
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
                    st.budget.mode = "degraded_fail_open"
            if st.db_pool is not None:
                try:
                    val = await st.db_pool.fetchval("SELECT 1")
                    db_ok = val == 1
                except Exception:
                    db_ok = False
            result["redis_mode"] = st.budget.mode
            result["deep"] = {"redis": redis_ok, "postgres": db_ok}
        return result

    @app.post("/mcp")
    async def mcp_jsonrpc(req: Request, body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        """Read-only JSON-RPC 2.0 endpoint exposing MCP platform intelligence tools."""
        _require_admin(req, authorization)
        rpc_id = body.get("id")
        method = body.get("method", "")
        params = body.get("params") or {}
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "Tomato AI Platform Intelligence", "version": "1.0.0"},
                    "capabilities": {"tools": {}},
                },
            }
        tools_meta = [
            {"name": "top_spending_teams", "description": "Top spending teams by INR in window", "inputSchema": {"type": "object", "properties": {"window": {"type": "string", "default": "24h"}}}},
            {"name": "get_provider_health", "description": "Circuit Breaker states for LLM providers", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "get_cache_stats", "description": "Semantic cache hit rate & INR savings", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "search_redacted_traces", "description": "Recent zero-PII trace summaries", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}}},
        ]
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": tools_meta}}
        if method == "tools/call":
            t_name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            dispatch: dict[str, Any] = {
                "top_spending_teams": mcp_server.top_spending_teams,
                "get_provider_health": mcp_server.get_provider_health,
                "provider_health_summary": mcp_server.provider_health_summary,
                "get_cache_stats": mcp_server.get_cache_stats,
                "cache_savings_report": mcp_server.cache_savings_report,
                "search_redacted_traces": mcp_server.search_redacted_traces,
                "recent_guardrail_blocks": mcp_server.recent_guardrail_blocks,
                "compare_eval_runs": mcp_server.compare_eval_runs,
            }
            fn = dispatch.get(t_name)
            if fn is None:
                return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Unknown tool: {t_name}"}}
            try:
                res = fn(**args)
                if hasattr(res, "__await__"):
                    res = await res
            except TypeError as exc:
                return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32602, "message": f"Invalid params: {exc}"}}
            except Exception:
                return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32603, "message": "Internal tool error"}}
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {"content": [{"type": "text", "text": orjson.dumps(res).decode("utf-8")}]}}
        return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}

    @app.get("/api/traces")
    async def list_traces(req: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        st = _state(req)
        if st.db_pool is not None:
            rows = await st.db_pool.fetch(
                """
                SELECT trace_id::text, session_id, team_id::text, route, policy, provider, model,
                       ab_variant, shadow, tokens_in, tokens_out, cost_micro_inr, saved_micro_inr,
                       latency_ms, gateway_overhead_ms, cache_hit, fallback_used,
                       pii_redacted_count, schema_repaired, guardrail_blocked, status, error
                FROM traces
                ORDER BY created_at DESC
                LIMIT $1
                """,
                limit,
            )
            if rows:
                return {"traces": [dict(r) for r in rows]}
        return {"traces": list(st.telemetry.recent_traces)[:limit]}

    @app.get("/api/metrics")
    async def get_metrics(req: Request) -> dict[str, Any]:
        st = _state(req)
        if st.db_pool is not None:
            row = await st.db_pool.fetchrow(
                """
                SELECT COUNT(*)::int AS total,
                       COUNT(*) FILTER (WHERE cache_hit)::int AS hits,
                       COUNT(*) FILTER (WHERE status >= 400)::int AS errors,
                       COALESCE(PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY latency_ms), 0)::float AS p50,
                       COALESCE(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY latency_ms), 0)::float AS p95,
                       COALESCE(SUM(cost_micro_inr), 0)::bigint AS cost_micro,
                       COALESCE(SUM(saved_micro_inr), 0)::bigint AS saved_micro
                FROM traces
                WHERE shadow = FALSE
                """
            )
            if row and int(row["total"]) > 0:
                total = int(row["total"])
                return {
                    "total_requests": total,
                    "cache_hit_rate": int(row["hits"]) / total,
                    "error_rate": int(row["errors"]) / total,
                    "p50_ms": round(float(row["p50"]), 2),
                    "p95_ms": round(float(row["p95"]), 2),
                    "total_cost_inr": round(int(row["cost_micro"]) / 1_000_000, 6),
                    "total_saved_inr": round(int(row["saved_micro"]) / 1_000_000, 6),
                }
        traces = list(st.telemetry.recent_traces)
        total = len(traces)
        hits = sum(1 for t in traces if t.get("cache_hit"))
        errors = sum(1 for t in traces if int(t.get("status", 200)) >= 400)
        latencies = sorted(float(t.get("latency_ms", 0.0)) for t in traces)
        p50 = latencies[total // 2] if total else 0.0
        p95 = latencies[min(total - 1, int(total * 0.95))] if total else 0.0
        return {
            "total_requests": total,
            "cache_hit_rate": (hits / total) if total else 0.0,
            "error_rate": (errors / total) if total else 0.0,
            "p50_ms": round(p50, 2),
            "p95_ms": round(p95, 2),
            "total_cost_inr": round(sum(int(t.get("cost_micro_inr", 0)) for t in traces) / 1_000_000, 6),
            "total_saved_inr": round(sum(int(t.get("saved_micro_inr", 0)) for t in traces) / 1_000_000, 6),
        }

    @app.get("/api/teams")
    async def list_teams(req: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        st = _state(req)
        records = await st.team_store.list_teams()
        teams = [
            {
                "id": t.id,
                "name": t.name,
                "key_prefix": t.key_prefix,
                "rpm_limit": t.rpm_limit,
                "budget_inr": round(t.budget_micro_inr / 1_000_000, 2),
                "routing_policy": t.routing_policy,
                "ab_config": t.ab_config,
                "shadow_config": t.shadow_config,
                "blocked_topics": t.blocked_topics,
            }
            for t in records
        ]
        return {"teams": teams}

    @app.patch("/api/teams/{team_id}")
    async def update_team(req: Request, team_id: str, body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        st = _state(req)
        team = st.team_store._by_id.get(team_id)
        if team is None:
            raise HTTPException(status_code=404, detail="Team not found")
        if "routing_policy" in body:
            team.routing_policy = body["routing_policy"]
        if "rpm_limit" in body:
            team.rpm_limit = int(body["rpm_limit"])
        if "budget_inr" in body:
            team.budget_micro_inr = int(float(body["budget_inr"]) * 1_000_000)
        if "ab_config" in body:
            team.ab_config = dict(body["ab_config"])
        if "shadow_config" in body:
            team.shadow_config = dict(body["shadow_config"])
        if "blocked_topics" in body:
            team.blocked_topics = list(body["blocked_topics"])
        st.team_store.put_local(team)
        if st.redis is not None:
            await st.redis.hset(f"tomato:budget:{team.id}", "budget_micro_inr", team.budget_micro_inr)
        if st.db_pool is not None:
            await st.db_pool.execute(
                """
                UPDATE teams
                SET routing_policy = $2, rpm_limit = $3, budget_micro_inr = $4,
                    ab_config = $5::jsonb, shadow_config = $6::jsonb, blocked_topics = $7
                WHERE id = $1::uuid
                """,
                team.id,
                team.routing_policy,
                team.rpm_limit,
                team.budget_micro_inr,
                orjson.dumps(team.ab_config).decode("utf-8"),
                orjson.dumps(team.shadow_config).decode("utf-8"),
                team.blocked_topics,
            )
        return {"status": "updated", "team_id": team.id}

    @app.get("/api/prompts")
    async def list_prompts(req: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        return {"prompts": [p.model_dump() for p in _state(req).prompt_registry.list_all()]}

    @app.post("/api/prompts")
    async def create_prompt(req: Request, body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        pt = await _state(req).prompt_registry.create_prompt(
            name=str(body["name"]),
            template=str(body["template"]),
            status=str(body.get("status", "draft")),
        )
        return pt.model_dump()

    @app.post("/api/prompts/{name}/{version}/promote")
    async def promote_prompt(req: Request, name: str, version: int, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        pt = await _state(req).prompt_registry.promote(name, version)
        if pt is None:
            raise HTTPException(status_code=404, detail="Prompt version not found")
        return pt.model_dump()

    @app.get("/api/evals/runs")
    async def list_eval_runs(req: Request, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        return {"runs": [r.model_dump() for r in _state(req).eval_runner.runs.values()]}

    @app.post("/api/evals/run")
    async def trigger_eval_run(req: Request, body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(req, authorization)
        st = _state(req)
        items = [EvalItem(**it) for it in body["items"]]
        cands = resolve_candidates(body.get("model", "auto"), "cheapest", st.provider_client)
        if not cands:
            raise HTTPException(status_code=503, detail="No configured LLM providers available")

        async def invoke_fn(rendered: str, model_id: str) -> tuple[str, float, int]:
            last_err: str | None = None
            for idx, cand in enumerate(cands):
                target_model = model_id if (idx == 0 and model_id and model_id != "auto") else cand.model
                t0 = time.perf_counter()
                try:
                    data, lat_ms = await st.provider_client.chat_completion(
                        cand.provider,
                        target_model,
                        {"messages": [{"role": "user", "content": rendered}], "temperature": 0.0, "max_tokens": 256},
                    )
                    txt = str((data.get("choices") or [{}])[0].get("message", {}).get("content", ""))
                    u = data.get("usage") or {}
                    c_micro = compute_cost_micro_inr(target_model, int(u.get("prompt_tokens") or 10), int(u.get("completion_tokens") or 10))
                    return txt, lat_ms or (time.perf_counter() - t0) * 1000.0, c_micro
                except Exception as exc:
                    last_err = f"{cand.provider}: {exc}"
                    continue
            raise HTTPException(status_code=502, detail=f"All eval providers failed: {last_err}")

        summary = await st.eval_runner.run_eval(
            name=str(body.get("name", "eval-run")),
            prompt_name=str(body["prompt_name"]),
            prompt_version=int(body["prompt_version"]),
            model=str(body.get("model") or cands[0].model),
            dataset=items,
            invoke_fn=invoke_fn,
        )
        return summary.model_dump()

    @app.post("/api/agent/refund")
    async def run_refund_agent(req: Request, body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        st = _state(req)
        await _authenticate(req, authorization)
        raw_key = authorization[7:].strip() if authorization else ""
        session_id = str(body.get("session_id") or f"sess-{uuid.uuid4().hex[:8]}")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=req.app), base_url="http://tomato-gateway") as gw_client:
            try:
                result = await st.refund_agent.run_turn(
                    gateway_client=gw_client,
                    api_key=raw_key,
                    user_message=str(body["message"]),
                    session_id=session_id,
                )
            except httpx.HTTPStatusError as exc:
                raise HTTPException(
                    status_code=exc.response.status_code,
                    detail=exc.response.text[:400],
                ) from exc
        return result

    @app.get("/api/shadow/compare")
    async def shadow_compare(req: Request) -> dict[str, Any]:
        return {"comparisons": list(_state(req).shadow_runner.comparisons)}

    @app.get("/api/ab/metrics")
    async def ab_metrics(req: Request) -> dict[str, Any]:
        traces = list(_state(req).telemetry.recent_traces)
        return compute_ab_z_test(traces)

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

        client_ip = req.client.host if req.client else "unknown"
        now = time.monotonic()
        hits = st._ip_hits[client_ip]
        while hits and hits[0] < now - 60.0:
            hits.popleft()
        if len(hits) >= st.settings.eval_team_ip_rpm:
            raise HTTPException(status_code=429, detail="Eval team creation IP rate limit exceeded")
        hits.append(now)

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
        x_tomato_no_cache: str | None = Header(default=None),
        x_tomato_session_id: str | None = Header(default=None),
        x_tomato_prompt_version: int = Header(default=1),
    ) -> Any:
        t_start = time.perf_counter()
        trace_id = str(uuid.uuid4())
        st = _state(req)
        team = await _authenticate(req, authorization)

        payload = body.model_dump(exclude_none=True)

        # M5 + Bonus 3: Pre-provider PII redaction (English + Hindi/Hinglish + Verhoeff Aadhaar)
        cleaned_messages, pii_count, _ephemeral_pii_map = redact_messages(payload["messages"])
        payload["messages"] = cleaned_messages

        # M5: Blocked-topics policy check
        blocked_topic = check_blocked_topics(cleaned_messages, team.blocked_topics)
        if blocked_topic is not None:
            lat_ms = (time.perf_counter() - t_start) * 1000.0
            st.telemetry.emit_nowait(
                {
                    "trace_id": trace_id,
                    "session_id": x_tomato_session_id,
                    "team_id": team.id,
                    "route": "/v1/chat/completions",
                    "policy": team.routing_policy,
                    "provider": "guardrail",
                    "model": body.model,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "cost_micro_inr": 0,
                    "saved_micro_inr": 0,
                    "latency_ms": lat_ms,
                    "gateway_overhead_ms": lat_ms,
                    "embed_ms": 0.0,
                    "upstream_ms": 0.0,
                    "ttfb_ms": lat_ms,
                    "cache_hit": False,
                    "fallback_used": False,
                    "fallback_chain": [],
                    "pii_redacted_count": pii_count,
                    "schema_repaired": False,
                    "guardrail_blocked": True,
                    "status": 400,
                    "error": f"Blocked topic: {blocked_topic}",
                }
            )
            return ORJSONResponse(
                status_code=400,
                content={
                    "error": {
                        "message": f"Request blocked by team policy (topic: {blocked_topic})",
                        "type": "policy_violation",
                        "code": "blocked_topic",
                    }
                },
            )

        candidates = resolve_candidates(body.model, team.routing_policy, st.provider_client)
        if not candidates:
            raise HTTPException(status_code=503, detail="No configured LLM providers available")

        ab_variant_name: str | None = None
        ab_experiment_id: str | None = team.ab_config.get("experiment_id") if team.ab_config else None
        ab_choice = select_ab_variant(
            team.ab_config,
            x_tomato_session_id,
            team_id=team.id,
            prompt_text=canonical_query_text(cleaned_messages),
        )
        if ab_choice is not None:
            ab_variant_name = str(ab_choice.get("name", "A"))
            if ab_choice.get("model"):
                candidates = resolve_candidates(str(ab_choice["model"]), team.routing_policy, st.provider_client)

        effective_model = candidates[0].model
        rf_hash = compute_response_format_hash(body.response_format)
        max_tok = body.max_tokens or 1024
        no_cache = (x_tomato_no_cache or "").lower() == "true"
        cache_eligible = is_cache_eligible(payload, no_cache_header=no_cache, pii_redacted_count=pii_count)

        est_in = estimate_messages_tokens(cleaned_messages)
        est_out = min(max_tok, 512)
        est_tokens = est_in + est_out
        est_cost_micro = compute_cost_micro_inr(effective_model, est_in, est_out)

        # M4: Semantic Cache Lookup (L1 Redis -> L2 pgvector HNSW 384-dim)
        cached_embedding: list[float] | None = None
        embed_ms = 0.0
        if cache_eligible:
            hit, cached_embedding, embed_ms = await st.cache.lookup(
                team_id=team.id,
                model_policy=team.routing_policy,
                effective_model=effective_model,
                prompt_version=x_tomato_prompt_version,
                max_tokens=max_tok,
                response_format_hash=rf_hash,
                messages=cleaned_messages,
            )
            if hit is not None:
                total_ms = (time.perf_counter() - t_start) * 1000.0
                gw_ms = max(0.01, total_ms - embed_ms)
                st.telemetry.emit_nowait(
                    {
                        "trace_id": trace_id,
                        "session_id": x_tomato_session_id,
                        "team_id": team.id,
                        "route": "/v1/chat/completions",
                        "policy": team.routing_policy,
                        "provider": f"cache:{hit.tier}",
                        "model": effective_model,
                        "tokens_in": est_in,
                        "tokens_out": 0,
                        "cost_micro_inr": 0,
                        "saved_micro_inr": est_cost_micro,
                        "latency_ms": total_ms,
                        "gateway_overhead_ms": gw_ms,
                        "embed_ms": embed_ms,
                        "upstream_ms": 0.0,
                        "ttfb_ms": total_ms,
                        "cache_hit": True,
                        "fallback_used": False,
                        "fallback_chain": [],
                        "pii_redacted_count": pii_count,
                        "schema_repaired": False,
                        "guardrail_blocked": False,
                        "status": 200,
                        "error": None,
                    }
                )
                cache_headers = {
                    "X-Tomato-Cache-Hit": "true",
                    "X-Tomato-Cache-Tier": hit.tier,
                    "X-Tomato-Provider": f"cache:{hit.tier}",
                    "X-Tomato-Model": effective_model,
                    "X-Gateway-Overhead-Ms": f"{gw_ms:.2f}",
                    "Server-Timing": f"gw;dur={gw_ms:.2f}, embed;dur={embed_ms:.2f}, upstream;dur=0.00",
                }
                if not body.stream:
                    return ORJSONResponse(content=hit.response_json, headers=cache_headers)

                content_text = str(
                    (hit.response_json.get("choices") or [{}])[0].get("message", {}).get("content", "")
                )

                async def cached_sse() -> AsyncIterator[bytes]:
                    chunk_obj = {
                        "id": f"cmpl-cache-{trace_id[:8]}",
                        "object": "chat.completion.chunk",
                        "model": effective_model,
                        "choices": [{"index": 0, "delta": {"content": content_text}, "finish_reason": "stop"}],
                    }
                    yield f"data: {orjson.dumps(chunk_obj).decode('utf-8')}\n\n".encode()
                    yield b"data: [DONE]\n\n"

                return StreamingResponse(cached_sse(), media_type="text/event-stream", headers=cache_headers)

        # M3: Atomic Budget & RPM Reservation
        minute_bucket = int(time.time() // 60)
        reservation = await st.budget.reserve(
            team,
            minute_bucket,
            est_cost_micro,
            est_tokens,
            fail_closed=st.settings.budget_fail_closed,
        )
        if not reservation.allowed:
            if reservation.reason == "budget_backend_unavailable":
                return ORJSONResponse(
                    status_code=503,
                    headers={"Retry-After": "5"},
                    content={"error": {"message": "Budget backend unavailable (fail-closed)", "type": "service_unavailable", "code": "budget_backend_unavailable"}},
                )
            headers = {"Retry-After": str(max(1, reservation.retry_after))} if reservation.reason == "rate_limit_exceeded" else {}
            lat_ms = (time.perf_counter() - t_start) * 1000.0
            st.telemetry.emit_nowait(
                {
                    "trace_id": trace_id,
                    "session_id": x_tomato_session_id,
                    "team_id": team.id,
                    "route": "/v1/chat/completions",
                    "policy": team.routing_policy,
                    "provider": "budget",
                    "model": effective_model,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "cost_micro_inr": 0,
                    "saved_micro_inr": 0,
                    "latency_ms": lat_ms,
                    "gateway_overhead_ms": lat_ms,
                    "embed_ms": embed_ms,
                    "upstream_ms": 0.0,
                    "ttfb_ms": lat_ms,
                    "cache_hit": False,
                    "fallback_used": False,
                    "fallback_chain": [],
                    "pii_redacted_count": pii_count,
                    "schema_repaired": False,
                    "guardrail_blocked": False,
                    "status": 429,
                    "error": reservation.reason,
                }
            )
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
                await st.budget.reconcile(team.id, est_cost_micro, est_tokens, 0, 0)
                raise HTTPException(
                    status_code=502,
                    detail={"error": {"message": f"All providers failed: {err}", "type": "upstream_error", "chain": err.chain}},
                ) from err

            # M5: JSON-schema output validation with exactly 1 automatic repair retry
            schema_repaired = False
            msg_content = str((data.get("choices") or [{}])[0].get("message", {}).get("content", ""))
            valid_schema, schema_err = validate_json_schema_output(msg_content, body.response_format)
            if not valid_schema and schema_err:
                repair_payload = dict(payload)
                repair_payload["messages"] = [
                    *payload["messages"],
                    {"role": "assistant", "content": msg_content},
                    {"role": "user", "content": f"Your previous JSON failed schema validation: {schema_err}. Output ONLY valid JSON matching the schema."},
                ]
                try:
                    rep_data, used_provider, used_model, rep_ms, _, _ = await execute_with_fallback(
                        candidates, st.provider_client, st.breakers, repair_payload, chaos_provider=chaos_provider
                    )
                    upstream_ms += rep_ms
                    rep_content = str((rep_data.get("choices") or [{}])[0].get("message", {}).get("content", ""))
                    rep_valid, _ = validate_json_schema_output(rep_content, body.response_format)
                    if rep_valid:
                        data = rep_data
                        msg_content = rep_content
                        schema_repaired = True
                        valid_schema = True
                except Exception:
                    pass

            # Patch 4: Scrub PII on LLM output before trace/cache persistence
            out_redaction = redact_pii(msg_content)
            total_pii_count = pii_count + out_redaction.count

            usage = data.get("usage") or {}
            actual_in = int(usage.get("prompt_tokens") or est_in)
            actual_out = int(usage.get("completion_tokens") or estimate_tokens(msg_content))
            actual_cost_micro = compute_cost_micro_inr(used_model, actual_in, actual_out)
            await st.budget.reconcile(team.id, est_cost_micro, est_tokens, actual_cost_micro, actual_in + actual_out)

            if cache_eligible and valid_schema and out_redaction.count == 0:
                try:
                    await st.cache.store(
                        team_id=team.id,
                        model_policy=team.routing_policy,
                        effective_model=effective_model,
                        prompt_version=x_tomato_prompt_version,
                        max_tokens=max_tok,
                        response_format_hash=rf_hash,
                        messages=cleaned_messages,
                        response_json=data,
                        embedding=cached_embedding,
                    )
                except Exception:
                    pass

            total_ms = (time.perf_counter() - t_start) * 1000.0
            gw_ms = max(0.01, total_ms - upstream_ms - embed_ms)
            st.telemetry.emit_nowait(
                {
                    "trace_id": trace_id,
                    "session_id": x_tomato_session_id,
                    "team_id": team.id,
                    "route": "/v1/chat/completions",
                    "policy": team.routing_policy,
                    "provider": used_provider,
                    "model": used_model,
                    "ab_variant": ab_variant_name,
                    "ab_experiment_id": ab_experiment_id,
                    "shadow": False,
                    "tokens_in": actual_in,
                    "tokens_out": actual_out,
                    "cost_micro_inr": actual_cost_micro,
                    "saved_micro_inr": 0,
                    "latency_ms": total_ms,
                    "gateway_overhead_ms": gw_ms,
                    "embed_ms": embed_ms,
                    "upstream_ms": upstream_ms,
                    "ttfb_ms": total_ms,
                    "cache_hit": False,
                    "fallback_used": fallback_used,
                    "fallback_chain": chain,
                    "pii_redacted_count": total_pii_count,
                    "schema_repaired": schema_repaired,
                    "guardrail_blocked": False,
                    "status": 200,
                    "error": None,
                }
            )
            if team.shadow_config.get("enabled") and team.shadow_config.get("provider"):
                st.shadow_runner.schedule(
                    team_id=team.id,
                    primary_provider=used_provider,
                    primary_model=used_model,
                    primary_content=msg_content,
                    primary_latency_ms=upstream_ms,
                    primary_cost_micro=actual_cost_micro,
                    shadow_provider=str(team.shadow_config["provider"]),
                    shadow_model=str(team.shadow_config.get("model") or used_model),
                    payload=payload,
                )
            resp_headers = {
                "X-Tomato-Trace-Id": trace_id,
                "X-Tomato-Cache-Hit": "false",
                "X-Tomato-Provider": used_provider,
                "X-Tomato-Model": used_model,
                "X-Tomato-Fallback-Used": str(fallback_used).lower(),
                "X-Tomato-Schema-Repaired": str(schema_repaired).lower(),
                "X-Gateway-Overhead-Ms": f"{gw_ms:.2f}",
                "Server-Timing": f"gw;dur={gw_ms:.2f}, embed;dur={embed_ms:.2f}, upstream;dur={upstream_ms:.2f}",
            }
            return ORJSONResponse(content=data, headers=resp_headers)

        # SSE Streaming path
        async def sse_generator() -> AsyncIterator[bytes]:
            streamed_text: list[str] = []
            usage_in = est_in
            usage_out = 0
            used_model = effective_model
            used_provider = candidates[0].provider
            fallback_used = False
            chain: list[str] = []
            success = False
            ttfb_ms = 0.0

            for idx, cand in enumerate(candidates):
                if idx > 0:
                    fallback_used = True
                cb = st.breakers[cand.provider]
                if chaos_provider == cand.provider:
                    chain.append(f"{cand.provider}:chaos")
                    await cb.record_failure(status_code=503, is_chaos=True)
                    continue
                if not await cb.allow_request():
                    chain.append(f"{cand.provider}:cb_open")
                    continue

                chain.append(cand.provider)
                used_model = cand.model
                used_provider = cand.provider
                try:
                    async for chunk in st.provider_client.stream_chat_completion(cand.provider, cand.model, payload):
                        if not success:
                            ttfb_ms = (time.perf_counter() - t_start) * 1000.0
                        success = True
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
                    if success or not should_retry_or_fallback(err):
                        yield f"data: {orjson.dumps({'error': {'message': err.message}}).decode('utf-8')}\n\n".encode()
                        yield b"data: [DONE]\n\n"
                        break
                    await backoff_with_jitter(idx)

            if not success:
                await st.budget.reconcile(team.id, est_cost_micro, est_tokens, 0, 0)
                yield b'data: {"error":{"message":"All providers failed"}}\n\n'
                yield b"data: [DONE]\n\n"
                return

            full_out = "".join(streamed_text)
            if usage_out == 0:
                usage_out = estimate_tokens(full_out)
            out_red = redact_pii(full_out)
            actual_cost = compute_cost_micro_inr(used_model, usage_in, usage_out)
            await st.budget.reconcile(team.id, est_cost_micro, est_tokens, actual_cost, usage_in + usage_out)

            total_ms = (time.perf_counter() - t_start) * 1000.0
            st.telemetry.emit_nowait(
                {
                    "trace_id": trace_id,
                    "session_id": x_tomato_session_id,
                    "team_id": team.id,
                    "route": "/v1/chat/completions",
                    "policy": team.routing_policy,
                    "provider": used_provider,
                    "model": used_model,
                    "ab_variant": ab_variant_name,
                    "ab_experiment_id": ab_experiment_id,
                    "shadow": False,
                    "tokens_in": usage_in,
                    "tokens_out": usage_out,
                    "cost_micro_inr": actual_cost,
                    "saved_micro_inr": 0,
                    "latency_ms": total_ms,
                    "gateway_overhead_ms": max(0.01, ttfb_ms - embed_ms) if ttfb_ms else 0.0,
                    "embed_ms": embed_ms,
                    "upstream_ms": max(0.0, total_ms - ttfb_ms),
                    "ttfb_ms": ttfb_ms,
                    "cache_hit": False,
                    "fallback_used": fallback_used,
                    "fallback_chain": chain,
                    "pii_redacted_count": pii_count + out_red.count,
                    "schema_repaired": False,
                    "guardrail_blocked": False,
                    "status": 200,
                    "error": None,
                }
            )

        gw_pre_ms = (time.perf_counter() - t_start) * 1000.0
        return StreamingResponse(
            sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "X-Tomato-Trace-Id": trace_id,
                "X-Gateway-Overhead-Ms": f"{gw_pre_ms:.2f}",
                "Server-Timing": f"gw;dur={gw_pre_ms:.2f}, embed;dur={embed_ms:.2f}",
            },
        )

    return app


app = create_app()
