from __future__ import annotations

from collections import defaultdict
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP

mcp = FastMCP("Tomato AI Platform Intelligence")

# Shared runtime state hook (bound by gateway or standalone test harness)
_STATE_PROVIDER: Any = None


def bind_state(app_state: Any) -> None:
    global _STATE_PROVIDER
    _STATE_PROVIDER = app_state


def _get_traces() -> list[dict[str, Any]]:
    if _STATE_PROVIDER is None:
        return []
    return list(_STATE_PROVIDER.telemetry.recent_traces)


@mcp.tool()
def top_spending_teams(window: str = "24h") -> list[dict[str, Any]]:
    """Return top spending teams ranked by total INR spend in the requested window."""
    spend_by_team: dict[str, int] = defaultdict(int)
    reqs_by_team: dict[str, int] = defaultdict(int)
    for t in _get_traces():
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
def cache_savings_report() -> dict[str, Any]:
    """Return semantic cache hit rate and total INR saved."""
    traces = _get_traces()
    total = len(traces)
    hits = [t for t in traces if t.get("cache_hit")]
    saved_micro = sum(int(t.get("saved_micro_inr", 0)) for t in hits)
    return {
        "total_requests": total,
        "cache_hits": len(hits),
        "cache_hit_rate": round(len(hits) / total, 4) if total else 0.0,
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
def recent_guardrail_blocks(limit: int = 20) -> list[dict[str, Any]]:
    """Return recent guardrail-blocked or PII-redacted trace summaries (zero raw PII)."""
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


if __name__ == "__main__":
    mcp.run()
