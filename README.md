# Tomato AI Platform (India AI Open · Round 2 · AI Engineer — Scale)

**Deterministic LLM Gateway, Semantic Cache, EN/HI Guardrails, Prompt Evals, Refund-Resolution Agent, Shadow Traffic, A/B Routing & FastMCP Intelligence.**

> *"LLMs advise; the deterministic state machine decides."*

---

## Feature Status Matrix

| ID | Capability | Status | Key Implementation |
| :--- | :--- | :--- | :--- |
| **M1** | OpenAI-Compat Gateway | Verified | FastAPI + `orjson` + pooled `httpx.AsyncClient`, SHA-256 keys, sync/SSE/tools/`json_schema` |
| **M2** | Routing & Circuit Breaker | Verified | `cheapest`/`fastest`/`best`, `3s/8s/12s` timeouts, CB trips only on `429`/`5xx`/timeout, `X-Tomato-Chaos` |
| **M3** | Atomic INR Budgets & RPM | Verified | Redis Lua `micro_inr` (`bigint`), cold-key `HSETNX` hydration, full refund on failure, `429` envelopes |
| **M4** | 2-Tier Semantic Cache | Verified | L1 Redis exact hash + L2 `pgvector` HNSW (`vector(384)` `fastembed`, `iterative_scan`), cache-hit traces |
| **M5+B3** | EN/HI/Hinglish Guardrails | Verified | Devanagari digit norm + Aadhaar `[2-9]` + Verhoeff checksum, PAN/Phone/Email/UPI, output scrub, 1-retry JSON repair |
| **M6** | Prompt Registry & Evals | Verified | Versioned templates, Pub/Sub + 30s TTL fallback, v1 vs v2 runner, `refusal_count` zero-div guard |
| **M7** | Async Observability | Verified | Non-blocking bounded queue -> Redis Streams `XADD` -> lifespan `XREADGROUP` worker + DLQ |
| **M8** | Tomato Refund Agent | Verified | Calls ONLY `/v1/chat/completions`, Mock Orders DB + Hybrid RAG (`BM25` + `vector(384)` + RRF + safety filter) |
| **G1** | Dark-Mode Control Plane | Verified | Next.js 15 (`apps/web`) — Overview, Teams/A/B, Prompts/Evals, Traces/Shadow, Refund Agent Playground |
| **G2** | 50-SSE Load Test | Verified | `scripts/load_test.py` (`Server-Timing: gw, embed, upstream`) |
| **G3** | Shadow Traffic | Verified | Async post-response mirror, skips Lua budget & cache writes under separate daily cap |
| **B1** | FastMCP Server | Verified | `services/mcp/server.py` (`top_spending_teams`, `provider_health_summary`, `cache_savings_report`, `compare_eval_runs`, `recent_guardrail_blocks`) |
| **B2** | A/B Routing + z-test | Verified | Weighted split + sticky session hash + two-sample z-test & p-value |

---

## Measured G2 Load Test Results (`scripts/load_test.py`)

Command:
```bash
python scripts/load_test.py --concurrency 50
```

Measured output (`scripts/load_test_result.json`, local ASGI with simulated 20 ms upstream SSE):
- **Concurrency:** `50` simultaneous SSE streams (`50/50` HTTP `200`, `0` errors)
- **Gateway Overhead (`X-Gateway-Overhead-Ms` / `Server-Timing: gw`):**
  - **p50:** `1.32 ms`
  - **p95:** `2.14 ms` *(Target: `< 50 ms`, Stretch: `< 15 ms`)*
  - **p99:** `69.84 ms`

---

## Quickstart (Local)

```bash
cp .env.example .env
# Add GROQ_API_KEY, GEMINI_API_KEY, DATABASE_URL, REDIS_URL
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -v tests/
.venv\Scripts\python.exe -m uvicorn services.gateway.main:app --port 8000
```

Frontend (`apps/web`):
```bash
cd apps/web && npm install && npm run dev
```

### Eval Hooks (`ENABLE_EVAL_HOOKS=true`, default `true`)
- `GET /api/eval/providers` -> `{"providers": ["groq", "gemini"]}`
- `POST /api/eval/team` -> mints show-once `api_key` (`tmt_...`), guarded by per-IP RPM + `GLOBAL_EVAL_DAILY_CAP_INR`
- `GET /api/health?deep=true` -> checks Postgres + Redis + Circuit Breaker states (used by 10-min uptime cron)

---

## FastMCP Demo Query (`services/mcp/server.py`)
`"which team spent the most yesterday?"` -> invokes `top_spending_teams(window="yesterday")` and returns ranked INR spend + request counts from `services/mcp/server.py`.

---

## AI Usage Log
See [AI_USAGE_LOG.md](./AI_USAGE_LOG.md) for the full transparent breakdown of AI-assisted scaffolding vs. human architecture, patches, and verification.
