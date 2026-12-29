from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from services.gateway.config import Settings
from services.gateway.lua_scripts import BudgetEnforcer
from services.gateway.main import create_app
from services.gateway.schemas import TeamRecord


class _FailingRedis:
    def register_script(self, script: str):
        async def _boom(*args, **kwargs):
            raise RuntimeError("redis down")

        return _boom


class _FallbackTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.hosts: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.hosts.append(request.url.host)
        if "api.groq.com" in request.url.host:
            return httpx.Response(503, json={"error": {"message": "groq down"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Eligible for refund"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 5},
            },
        )


@pytest.mark.asyncio
async def test_budget_fail_closed_vs_fail_open():
    team = TeamRecord(
        id="t-1",
        name="t",
        api_key_hash="h",
        key_prefix="p",
        rpm_limit=10,
        token_budget=1000,
        budget_micro_inr=1_000_000,
    )
    enforcer = BudgetEnforcer(_FailingRedis())
    res_open = await enforcer.reserve(team, 1, 100, 10, fail_closed=False)
    assert res_open.allowed is True
    assert enforcer.mode == "degraded_fail_open"

    res_closed = await enforcer.reserve(team, 1, 100, 10, fail_closed=True)
    assert res_closed.allowed is False
    assert res_closed.reason == "budget_backend_unavailable"
    assert enforcer.mode == "fail_closed_unavailable"


def test_require_admin_auth_blocks_unauth_and_allows_bearer():
    settings = Settings(
        groq_api_key="g",
        openrouter_api_key="",
        gemini_api_key="",
        database_url="",
        redis_url="",
        require_admin_auth=True,
        admin_secret_token="super-secret-admin",
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        assert client.get("/api/teams").status_code == 401
        assert client.post("/api/prompts", json={"name": "p", "template": "hi"}).status_code == 401
        assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
        assert client.get("/api/teams", headers={"Authorization": "Bearer wrong"}).status_code == 401

        r_ok = client.get("/api/teams", headers={"Authorization": "Bearer super-secret-admin"})
        assert r_ok.status_code == 200
        r_mcp = client.post(
            "/mcp",
            headers={"Authorization": "Bearer super-secret-admin"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert r_mcp.status_code == 200


def test_eval_run_falls_back_to_secondary_provider():
    transport = _FallbackTransport()
    settings = Settings(
        groq_api_key="g",
        openrouter_api_key="or",
        gemini_api_key="",
        database_url="",
        redis_url="",
    )
    app = create_app(settings=settings, transport=transport)
    with TestClient(app) as client:
        client.post("/api/prompts", json={"name": "ref", "template": "Q: {{q}}", "status": "active"})
        r = client.post(
            "/api/evals/run",
            json={
                "name": "fallback-eval",
                "prompt_name": "ref",
                "prompt_version": 1,
                "model": "auto",
                "items": [{"id": "1", "variables": {"q": "cold food"}, "expected": "refund"}],
            },
        )
        assert r.status_code == 200
        assert r.json()["accuracy"] == 1.0
        assert transport.hosts[0] == "api.groq.com"
        assert len(transport.hosts) >= 2
