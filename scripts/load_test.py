"""G2 Load Test: 50 concurrent SSE streaming requests measuring pure gateway overhead."""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
import orjson

_GW_RE = re.compile(r"gw;dur=([0-9.]+)")
_EMBED_RE = re.compile(r"embed;dur=([0-9.]+)")


async def fire_one(client: httpx.AsyncClient, api_key: str, idx: int) -> dict:
    t0 = time.perf_counter()
    ttfb_ms = 0.0
    gw_ms = 0.0
    embed_ms = 0.0
    status = 0

    async with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "X-Tomato-No-Cache": "true",
            "X-Tomato-Session-Id": f"load-{idx}",
        },
        json={
            "model": "auto",
            "stream": True,
            "max_tokens": 64,
            "messages": [{"role": "user", "content": f"Load test ping #{idx}"}],
        },
    ) as resp:
        status = resp.status_code
        st = resp.headers.get("Server-Timing", "")
        m_gw = _GW_RE.search(st)
        m_em = _EMBED_RE.search(st)
        if m_gw:
            gw_ms = float(m_gw.group(1))
        elif resp.headers.get("X-Gateway-Overhead-Ms"):
            gw_ms = float(resp.headers["X-Gateway-Overhead-Ms"])
        if m_em:
            embed_ms = float(m_em.group(1))

        async for line in resp.aiter_lines():
            if line and ttfb_ms == 0.0:
                ttfb_ms = (time.perf_counter() - t0) * 1000.0
    total_ms = (time.perf_counter() - t0) * 1000.0
    return {"status": status, "gw_ms": gw_ms, "embed_ms": embed_ms, "ttfb_ms": ttfb_ms, "total_ms": total_ms}


def percentile(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(len(s) * p))
    return round(s[idx], 3)


async def run_load_test(base_url: str | None, concurrency: int = 50, out_path: str = "scripts/load_test_result.json") -> dict:
    if base_url is None:
        # Local in-process ASGI benchmark with simulated 20ms upstream SSE
        import fakeredis.aioredis as fakeredis
        from services.gateway.config import Settings
        from services.gateway.main import create_app

        class SimTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                await asyncio.sleep(0.02)
                sse = (
                    b'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"ok"}}]}\n\n'
                    b'data: {"id":"c1","object":"chat.completion.chunk","choices":[],"usage":{"prompt_tokens":8,"completion_tokens":2}}\n\n'
                    b"data: [DONE]\n\n"
                )
                return httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"})

        app = create_app(
            Settings(groq_api_key="gsk_bench", gemini_api_key="gem_bench"),
            transport=SimTransport(),
            redis_client=fakeredis.FakeRedis(decode_responses=False),
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://tomato-local") as client:
                team = (await client.post("/api/eval/team", json={"rpm": 500, "budget_inr": 100.0})).json()
                results = await asyncio.gather(*(fire_one(client, team["api_key"], i) for i in range(concurrency)))
    else:
        async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
            team = (await client.post("/api/eval/team", json={"rpm": 500, "budget_inr": 100.0})).json()
            results = await asyncio.gather(*(fire_one(client, team["api_key"], i) for i in range(concurrency)))

    ok = [r for r in results if r["status"] == 200]
    gw_vals = [r["gw_ms"] for r in ok]
    ttfb_vals = [r["ttfb_ms"] for r in ok]
    summary = {
        "mode": "local_asgi" if base_url is None else base_url,
        "concurrency": concurrency,
        "success_count": len(ok),
        "error_count": len(results) - len(ok),
        "gateway_overhead_ms": {
            "p50": percentile(gw_vals, 0.50),
            "p95": percentile(gw_vals, 0.95),
            "p99": percentile(gw_vals, 0.99),
        },
        "ttfb_ms": {
            "p50": percentile(ttfb_vals, 0.50),
            "p95": percentile(ttfb_vals, 0.95),
            "p99": percentile(ttfb_vals, 0.99),
        },
    }
    Path(out_path).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=None, help="Target gateway URL (omit for local ASGI benchmark)")
    parser.add_argument("--concurrency", type=int, default=50)
    parser.add_argument("--out", default="scripts/load_test_result.json")
    args = parser.parse_args()
    asyncio.run(run_load_test(args.url, args.concurrency, args.out))
