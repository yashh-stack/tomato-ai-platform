from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from typing import Any

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("Tomato AI Platform Intelligence")

_STATE_PROVIDER: Any = None


def bind_state(app_state: Any) -> None:
    global _STATE_PROVIDER
    _STATE_PROVIDER = app_state


def _get_traces() -> list[dict[str, Any]]:
    if _STATE_PROVIDER is None:
        return []
    return list(_STATE_PROVIDER.telemetry.recent_traces)


def _get_db_pool() -> Any:
    if _STATE_PROVIDER is None:
        return None
    return getattr(_STATE_PROVIDER, "db_pool", None)


async def _query_top_spending_pg(db_pool: Any, window: str) -> list[dict[str, Any]]:
    interval = timedelta(hours=24) if window in ("24h", "yesterday", "1d") else timedelta(days=7)
    rows = await db_pool.fetch(
        """
        SELECT t.team_id::text AS team_id,
               COALESCE(tm.name, t.team_id::text) AS team_name,
               SUM(t.cost_micro_inr)::bigint AS total_micro,
               COUNT(*)::int AS requests
        FROM traces t
        LEFT JOIN teams tm ON tm.id = t.team_id
        WHERE t.created_at >= NOW() - $1::interval
          AND t.shadow = FALSE
        GROUP BY t.team_id, tm.name
        ORDER BY total_micro DESC
        LIMIT 10
        """,
        interval,
    )
    return [
        {
            "team_id": r["team_id"],
            "team_name": r["team_name"],
            "window": window,
            "spent_inr": round(int(r["total_micro"]) / 1_000_000, 6),
            "requests": int(r["requests"]),
        }
        for r in rows
    ]


@mcp.tool()
async def top_spending_teams(window: str = "24h") -> list[dict[str, Any]]:
    """Return top spending teams ranked by total INR spend in the requested window."""
    db_pool = _get_db_pool()
    if db_pool is not None:
        return await _query_top_spending_pg(db_pool, window)

    spend_by_team: dict[str, int] = defaultdict(int)
    reqs_by_team: dict[str, int] = defaultdict(int)
    for t in _get_traces():
        if t.get("shadow"):
            continue
        tid = str(t.get("team_id") or "unknown")
        spend_by_team[tid] += int(t.get("cost_micro_inr", 0))
        reqs_by_team[tid] += 1

    team_names: dict[str, str] = {}
    if _STATE_PROVIDER is not None:
        for tid, team in _STATE_PROVIDER.team_store._by_id.items():
            team_names[tid] = team.name

    ranked = sorted(spend_by_team.items(), key=lambda x: x[1], reverse=True)
    return [
        {
            "team_id": tid,
            "team_name": team_names.get(tid, tid),
            "window": window,
            "spent_inr": round(micro / 1_000_000, 6),
            "requests": reqs_by_team[tid],
        }
        for tid, micro in ranked[:10]
    ]


@mcp.tool()
def provider_health_summary() -> dict[str, Any]:
    """Return Circuit Breaker state and recent failure counts for every configured LLM provider."""
    if _STATE_PROVIDER is None:
        return {"providers": {}}
    return {"providers": {name: cb.snapshot() for name, cb in _STATE_PROVIDER.breakers.items()}}


@mcp.tool()
async def cache_savings_report() -> dict[str, Any]:
    """Return semantic cache hit rate and total INR saved."""
    db_pool = _get_db_pool()
    if db_pool is not None:
        row = await db_pool.fetchrow(
            """
            SELECT COUNT(*)::int AS total,
                   COUNT(*) FILTER (WHERE cache_hit)::int AS hits,
                   COALESCE(SUM(saved_micro_inr) FILTER (WHERE cache_hit), 0)::bigint AS saved_micro
            FROM traces
            WHERE shadow = FALSE
            """
        )
        total = int(row["total"])
        hits = int(row["hits"])
        saved_micro = int(row["saved_micro"])
        return {
            "total_requests": total,
            "cache_hits": hits,
            "cache_hit_rate": round(hits / total, 4) if total else 0.0,
            "total_saved_inr": round(saved_micro / 1_000_000, 6),
        }

    traces = _get_traces()
    total = len(traces)
    hit_traces = [t for t in traces if t.get("cache_hit")]
    saved_micro = sum(int(t.get("saved_micro_inr", 0)) for t in hit_traces)
    return {
        "total_requests": total,
        "cache_hits": len(hit_traces),
        "cache_hit_rate": round(len(hit_traces) / total, 4) if total else 0.0,
        "total_saved_inr": round(saved_micro / 1_000_000, 6),
    }


@mcp.tool()
def compare_eval_runs(run_a: str, run_b: str) -> dict[str, Any]:
    """Compare two prompt/model evaluation runs side-by-side."""
    if _STATE_PROVIDER is None or not hasattr(_STATE_PROVIDER, "eval_runner"):
        return {"error": "Eval runner not bound"}
    runs = _STATE_PROVIDER.eval_runner.runs
    a = runs.get(run_a)
    b = runs.get(run_b)
    if not a or not b:
        return {"error": "One or both eval run IDs not found"}
    return {
        "run_a": a.model_dump(),
        "run_b": b.model_dump(),
        "accuracy_delta": round(b.accuracy - a.accuracy, 4),
        "faithfulness_delta": round(b.faithfulness - a.faithfulness, 4),
        "p95_ms_delta": round(b.p95_ms - a.p95_ms, 2),
    }


@mcp.tool()
async def recent_guardrail_blocks(limit: int = 20) -> list[dict[str, Any]]:
    """Return recent guardrail-blocked or PII-redacted trace summaries (zero raw PII)."""
    db_pool = _get_db_pool()
    if db_pool is not None:
        rows = await db_pool.fetch(
            """
            SELECT trace_id::text, team_id::text, pii_redacted_count, guardrail_blocked, error
            FROM traces
            WHERE guardrail_blocked = TRUE OR pii_redacted_count > 0
            ORDER BY created_at DESC
            LIMIT $1
            """,
            limit,
        )
        return [dict(r) for r in rows]

    blocked = [
        {
            "trace_id": t.get("trace_id"),
            "team_id": t.get("team_id"),
            "pii_redacted_count": t.get("pii_redacted_count", 0),
            "guardrail_blocked": t.get("guardrail_blocked", False),
            "error": t.get("error"),
        }
        for t in _get_traces()
        if t.get("guardrail_blocked") or int(t.get("pii_redacted_count", 0)) > 0
    ]
    return blocked[:limit]


@mcp.tool()
def get_provider_health() -> dict[str, Any]:
    """Alias for provider_health_summary: return Circuit Breaker state for all providers."""
    return provider_health_summary()


@mcp.tool()
async def get_cache_stats() -> dict[str, Any]:
    """Alias for cache_savings_report: return semantic cache hit rate and INR savings."""
    return await cache_savings_report()


@mcp.tool()
async def search_redacted_traces(limit: int = 20) -> list[dict[str, Any]]:
    """Return recent redacted trace summaries (zero raw PII)."""
    db_pool = _get_db_pool()
    if db_pool is not None:
        rows = await db_pool.fetch(
            """
            SELECT trace_id::text, team_id::text, provider, model, status,
                   cache_hit, pii_redacted_count, guardrail_blocked, latency_ms, cost_micro_inr
            FROM traces
            ORDER BY created_at DESC
            LIMIT $1
            """,
            limit,
        )
        return [dict(r) for r in rows]
    return [
        {
            "trace_id": t.get("trace_id"),
            "team_id": t.get("team_id"),
            "provider": t.get("provider"),
            "model": t.get("model"),
            "status": t.get("status"),
            "cache_hit": t.get("cache_hit", False),
            "pii_redacted_count": t.get("pii_redacted_count", 0),
        }
        for t in _get_traces()[:limit]
    ]


if __name__ == "__main__":
    mcp.run()
