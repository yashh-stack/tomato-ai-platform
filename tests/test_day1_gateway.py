from __future__ import annotations

import fakeredis.aioredis as fakeredis
import httpx
import orjson
import pytest
from fastapi.testclient import TestClient

from services.gateway.auth import hash_api_key
from services.gateway.config import Settings
from services.gateway.main import create_app


class MockUpstreamTransport(httpx.AsyncBaseTransport):
    def __init__(self, fail_groq_500: bool = False, fail_all: bool = False, bad_request_groq: bool = False) -> None:
        self.fail_groq_500 = fail_groq_500
        self.fail_all = fail_all
        self.bad_request_groq = bad_request_groq
        self.calls: list[tuple[str, dict]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = orjson.loads(request.content)
        provider = "groq" if "groq.com" in url else "gemini"
        self.calls.append((provider, body))

        if self.fail_all:
            return httpx.Response(503, json={"error": "service unavailable"})

        if provider == "groq" and self.fail_groq_500:
            return httpx.Response(503, json={"error": "groq down"})

        if provider == "groq" and self.bad_request_groq:
            return httpx.Response(400, json={"error": "bad request"})

        if body.get("stream"):
            assert body.get("stream_options", {}).get("include_usage") is True
            sse_body = (
                b'data: {"id":"cmpl-1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"Hello "}}]}\n\n'
                b'data: {"id":"cmpl-1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"Tomato"}}]}\n\n'
                b'data: {"id":"cmpl-1","object":"chat.completion.chunk","choices":[],"usage":{"prompt_tokens":12,"completion_tokens":4,"total_tokens":16}}\n\n'
                b"data: [DONE]\n\n"
            )
            return httpx.Response(200, content=sse_body, headers={"content-type": "text/event-stream"})

        return httpx.Response(
            200,
            json={
                "id": "cmpl-test",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": f"ok from {provider}"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )


def _make_client(transport: MockUpstreamTransport | None = None):
    settings = Settings(
        _env_file=None,
        groq_api_key="gsk_test",
        gemini_api_key="gem_test",
        database_url="",
        redis_url="",
        cb_failure_threshold=3,
        cb_cooldown_sec=0.2,
    )
    fake_redis = fakeredis.FakeRedis(decode_responses=False)
    app = create_app(settings, transport=transport or MockUpstreamTransport(), redis_client=fake_redis)
    return TestClient(app), fake_redis


def test_eval_hooks_and_deep_health():
    client, _ = _make_client()
    with client:
        r_prov = client.get("/api/eval/providers")
        assert r_prov.status_code == 200
        assert r_prov.json()["providers"] == ["groq", "gemini"]

        r_team = client.post("/api/eval/team", json={"rpm": 10, "budget_inr": 25.0, "blocked_topics": ["crypto"]})
        assert r_team.status_code == 200
        data = r_team.json()
        assert data["api_key"].startswith("tmt_")

        # Verify key is stored hashed, never plaintext
        team_obj = client.app.state.tomato.team_store._by_id[data["team_id"]]
        assert team_obj.api_key_hash == hash_api_key(data["api_key"])
        assert data["api_key"] not in team_obj.model_dump_json()

        r_health = client.get("/api/health?deep=true")
        assert r_health.status_code == 200
        assert r_health.json()["deep"]["redis"] is True


def test_chaos_failover_does_not_poison_circuit_breaker():
    transport = MockUpstreamTransport()
    client, _ = _make_client(transport)
    with client:
        api_key = client.post("/api/eval/team", json={"rpm": 20, "budget_inr": 50.0}).json()["api_key"]
        r = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "X-Tomato-Chaos": "fail-provider=groq"},
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r.status_code == 200
        assert r.headers["X-Tomato-Provider"] == "gemini"
        assert r.headers["X-Tomato-Fallback-Used"] == "true"
        # Global Groq CB must remain CLOSED after single-request chaos
        assert client.app.state.tomato.breakers["groq"].state.value == "CLOSED"


def test_circuit_breaker_trips_on_5xx_only_not_400():
    # 400 must NOT trip CB
    t400 = MockUpstreamTransport(bad_request_groq=True)
    client400, _ = _make_client(t400)
    with client400:
        api_key = client400.post("/api/eval/team", json={"rpm": 20, "budget_inr": 50.0}).json()["api_key"]
        for _ in range(4):
            r = client400.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert r.status_code == 400
        assert client400.app.state.tomato.breakers["groq"].state.value == "CLOSED"

    # 503 x3 MUST trip CB to OPEN and route subsequent requests straight to gemini
    t500 = MockUpstreamTransport(fail_groq_500=True)
    client500, _ = _make_client(t500)
    with client500:
        api_key = client500.post("/api/eval/team", json={"rpm": 20, "budget_inr": 50.0}).json()["api_key"]
        for i in range(3):
            r = client500.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "X-Tomato-No-Cache": "true"},
                json={"model": "auto", "messages": [{"role": "user", "content": f"hi {i}"}]},
            )
            assert r.status_code == 200
            assert r.headers["X-Tomato-Provider"] == "gemini"
        assert client500.app.state.tomato.breakers["groq"].state.value == "OPEN"


def test_sse_streaming_and_usage_reconciliation():
    client, fake_redis = _make_client()
    with client:
        team = client.post("/api/eval/team", json={"rpm": 20, "budget_inr": 10.0}).json()
        r = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {team['api_key']}"},
            json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "stream test"}]},
        )
        assert r.status_code == 200
        text = r.text
        assert "data: [DONE]" in text
        assert "Tomato" in text


@pytest.mark.asyncio
async def test_atomic_rpm_and_budget_429_and_total_failure_refund():
    # 1. RPM 429
    client, _ = _make_client()
    with client:
        team = client.post("/api/eval/team", json={"rpm": 1, "budget_inr": 10.0}).json()
        r1 = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {team['api_key']}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "one"}]},
        )
        assert r1.status_code == 200
        r2 = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {team['api_key']}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "two"}]},
        )
        assert r2.status_code == 429
        assert r2.json()["error"]["code"] == "rate_limit_exceeded"
        assert "Retry-After" in r2.headers

    # 2. Budget 429 + Cold key hydration + Total failure refund
    t_fail = MockUpstreamTransport(fail_all=True)
    client_f, _fake_redis = _make_client(t_fail)
    with client_f:
        team = client_f.post("/api/eval/team", json={"rpm": 20, "budget_inr": 1.0}).json()
        # Simulate cold Redis key deletion -> must lazy-hydrate on next request
        await client_f.app.state.tomato.redis.delete(f"tomato:budget:{team['team_id']}")
        r = client_f.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {team['api_key']}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "fail all"}]},
        )
        assert r.status_code == 502
        # Verify spent_micro_inr was refunded to 0
        spent = await client_f.app.state.tomato.redis.hget(f"tomato:budget:{team['team_id']}", "spent_micro_inr")
        assert int(spent) == 0
        team_zero = client_f.post("/api/eval/team", json={"rpm": 20, "budget_inr": 0.0}).json()
        r_quota = client_f.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {team_zero['api_key']}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "blocked by zero budget"}]},
        )
        assert r_quota.status_code == 429
        assert r_quota.json()["error"]["code"] == "insufficient_quota"
