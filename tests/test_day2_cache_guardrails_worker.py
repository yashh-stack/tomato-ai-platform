from __future__ import annotations

import fakeredis.aioredis as fakeredis
import httpx
import orjson
import pytest
from fastapi.testclient import TestClient

from services.gateway.config import Settings
from services.gateway.guardrails import redact_pii, verhoeff_valid
from services.gateway.main import create_app


class Day2MockTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.call_count = 0
        self.last_messages: list[dict] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.call_count += 1
        body = orjson.loads(request.content)
        self.last_messages = body["messages"]

        # Simulate schema repair: first call returns invalid JSON, repair retry returns valid JSON
        if body.get("response_format", {}).get("type") == "json_schema":
            if len(body["messages"]) == 1:
                content = '{"wrong_key": 123}'
            else:
                content = '{"status": "approved", "amount": 150}'
        else:
            content = "Your refund policy allows full refund for cold food."

        return httpx.Response(
            200,
            json={
                "id": f"cmpl-{self.call_count}",
                "object": "chat.completion",
                "model": body["model"],
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 15, "completion_tokens": 10, "total_tokens": 25},
            },
        )


def _make_client(transport: Day2MockTransport | None = None):
    settings = Settings(_env_file=None, groq_api_key="gsk_test", gemini_api_key="gem_test", database_url="", redis_url="", semantic_cache_threshold=0.90)
    fake_redis = fakeredis.FakeRedis(decode_responses=False)
    t = transport or Day2MockTransport()
    app = create_app(settings, transport=t, redis_client=fake_redis)
    return TestClient(app), t, fake_redis


def test_hindi_hinglish_pii_and_verhoeff_aadhaar_false_positive_guard():
    # Generate a mathematically valid Verhoeff 12-digit Aadhaar starting with 4
    valid_aadhaar = None
    for d in range(10):
        cand = f"41234567890{d}"
        if verhoeff_valid(cand):
            valid_aadhaar = cand
            break
    assert valid_aadhaar is not None

    # Mock order ID starting with 1 and invalid Verhoeff MUST NOT be redacted
    prompt = (
        f"मेरा नंबर +91 9876543210 है, आधार {valid_aadhaar[:4]} {valid_aadhaar[4:8]} {valid_aadhaar[8:]} "
        f"और पैन ABCDE1234F, UPI yash@okicici, Devanagari phone ९८११२२३३४४. "
        f"Order ID 123456789012 must stay intact."
    )
    res = redact_pii(prompt)
    assert "[REDACTED_AADHAAR_" in res.text
    assert "[REDACTED_PAN_" in res.text
    assert "[REDACTED_UPI_" in res.text
    assert "[REDACTED_PHONE_" in res.text
    assert "123456789012" in res.text
    assert valid_aadhaar[:4] not in res.text
    assert "ABCDE1234F" not in res.text


def test_semantic_cache_hit_metrics_and_tenant_isolation():
    transport = Day2MockTransport()
    client, _, _ = _make_client(transport)
    with client:
        key_a = client.post("/api/eval/team", json={"rpm": 30, "budget_inr": 50.0}).json()["api_key"]
        key_b = client.post("/api/eval/team", json={"rpm": 30, "budget_inr": 50.0}).json()["api_key"]

        # Miss for Team A
        r1 = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key_a}"},
            json={"model": "auto", "temperature": 0.1, "messages": [{"role": "user", "content": "What is the refund policy for cold biryani?"}]},
        )
        assert r1.status_code == 200
        assert r1.headers["X-Tomato-Cache-Hit"] == "false"
        assert transport.call_count == 1

        # L1 Hit for Team A (stream=True synthesizes SSE from cached response!)
        r2 = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key_a}"},
            json={"model": "auto", "temperature": 0.1, "stream": True, "messages": [{"role": "user", "content": "What is the refund policy for cold biryani?"}]},
        )
        assert r2.status_code == 200
        assert r2.headers["X-Tomato-Cache-Hit"] == "true"
        assert "data: [DONE]" in r2.text
        assert transport.call_count == 1  # Upstream NOT called

        # Verify cache-hit trace was emitted with cost=0 and saved>0
        traces = client.get("/api/traces").json()["traces"]
        hit_trace = traces[0]
        assert hit_trace["cache_hit"] is True
        assert hit_trace["cost_micro_inr"] == 0
        assert hit_trace["saved_micro_inr"] > 0

        # Team B MUST NOT hit Team A's cache
        r3 = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key_b}"},
            json={"model": "auto", "temperature": 0.1, "messages": [{"role": "user", "content": "What is the refund policy for cold biryani?"}]},
        )
        assert r3.status_code == 200
        assert r3.headers["X-Tomato-Cache-Hit"] == "false"
        assert transport.call_count == 2

        # Temporal bypass ('today')
        r4 = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key_a}"},
            json={"model": "auto", "temperature": 0.1, "messages": [{"role": "user", "content": "What is the refund policy today?"}]},
        )
        assert r4.headers["X-Tomato-Cache-Hit"] == "false"
        assert transport.call_count == 3


def test_blocked_topic_and_json_schema_one_retry_repair():
    transport = Day2MockTransport()
    client, _, _ = _make_client(transport)
    with client:
        key = client.post("/api/eval/team", json={"rpm": 30, "budget_inr": 50.0, "blocked_topics": ["cryptocurrency"]}).json()["api_key"]

        # Blocked topic returns 400
        rb = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Tell me about cryptocurrency investments"}]},
        )
        assert rb.status_code == 400
        assert rb.json()["error"]["code"] == "blocked_topic"

        # JSON schema repair retry (1 retry)
        schema = {
            "type": "json_schema",
            "json_schema": {
                "name": "refund_decision",
                "schema": {
                    "type": "object",
                    "properties": {"status": {"type": "string"}, "amount": {"type": "number"}},
                    "required": ["status", "amount"],
                },
            },
        }
        rs = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "response_format": schema, "messages": [{"role": "user", "content": "Decide refund"}]},
        )
        assert rs.status_code == 200
        assert rs.headers["X-Tomato-Schema-Repaired"] == "true"
        parsed = orjson.loads(rs.json()["choices"][0]["message"]["content"])
        assert parsed["status"] == "approved"
        assert transport.call_count == 2


@pytest.mark.asyncio
async def test_worker_consumes_redis_stream():
    client, _, _ = _make_client()
    with client:
        key = client.post("/api/eval/team", json={"rpm": 30, "budget_inr": 50.0}).json()["api_key"]
        r = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Hello worker"}]},
        )
        assert r.status_code == 200
        # Give background telemetry flusher + worker a brief tick to process
        import asyncio
        await asyncio.sleep(0.3)
        assert client.app.state.tomato.worker.persisted_count >= 1
