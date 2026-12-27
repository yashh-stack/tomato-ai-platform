# Tomato AI Platform

Production LLM Gateway, two-tier Semantic Cache, EN/HI/Hinglish Guardrails, Prompt Registry & Evals, Refund-Resolution Agent, Shadow Traffic, A/B Routing, and FastMCP Server.

[![CI](https://github.com/yashh-stack/tomato-ai-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/yashh-stack/tomato-ai-platform/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-black.svg)](https://nextjs.org/)

- **Live Control Plane (Incognito):** `https://web-five-ruddy-46.vercel.app`
- **Live Gateway API (`asia-south1`):** `https://tomato-gateway-261859968043.asia-south1.run.app` (`GET /health?deep=true`)
- **Demo Viewer Key:** `tmt_demo_tomato_viewer_key_2026` *(or mint an isolated team key via `POST /api/eval/team`)*

---

## Architecture

LLMs advise; the deterministic state machine decides. Input validation, PII scrubbing, budget checks, and circuit breaking run deterministically in Python and Redis Lua before any model call.

```mermaid
flowchart LR
    C["Client / Refund Agent"] -->|"POST /v1/chat/completions"| GW["FastAPI Gateway (Hot Path)"]
    subgraph HotPath["Hot Path (< 15 ms Overhead SLO)"]
        GW --> AUTH["SHA-256 Key Lookup (30s LRU + Postgres)"]
        AUTH --> PII["EN/HI PII Redactor (Regex + Verhoeff)"]
        PII --> TOPIC["Blocked-Topics Guard"]
        TOPIC --> L1["L1 Redis Exact Cache"]
        L1 -->|Miss| EMB["Local ONNX fastembed (384-dim)"]
        EMB --> L2["L2 pgvector HNSW (iterative_scan)"]
        L2 -->|Miss| LUA["Redis Lua: Atomic micro_inr Reserve"]
        LUA --> CB["Circuit Breaker + Policy Router"]
        CB -->|"Pooled httpx (3s/8s/12s)"| LLM["Groq / OpenRouter / Gemini"]
    end
    GW -.->|"put_nowait -> XADD"| RS[("Redis Stream: tomato:traces")]
    subgraph ColdPath["Cold / Async Path (Zero Client Blocking)"]
        RS -->|"XREADGROUP (1s->10s backoff)"| WK["Lifespan TraceWorker + DLQ"]
        WK -->|"Batch INSERT"| PG[("Postgres + pgvector")]
        GW -.->|"create_task"| SH["ShadowRunner (No Budget/Cache Write)"]
    end
```

- **CPU-First Hot Path:** In-process quantized ONNX embeddings (`fastembed`, 384-dim `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, `14.76 ms` warm on Hindi queries) and integer `micro_inr` Redis Lua billing (`1 INR = 1,000,000 micro_inr`) eliminate external embedding round-trips and 429s.
- **DPDP Act 2023 & UIDAI PII Minimization:** Prompts and LLM outputs are scrubbed before trace or cache persistence. Devanagari digits (`०-९`) normalize to ASCII before regex and Verhoeff Aadhaar checksum checks, preventing false positives on order IDs.

---

## Feature Matrix

| ID | Capability | Status | Implementation |
| :--- | :--- | :--- | :--- |
| **M1** | OpenAI-Compat Gateway | Verified | FastAPI + `orjson` + pooled `httpx.AsyncClient`, SHA-256 API keys, sync/SSE/tools/`json_schema` |
| **M2** | Routing & Circuit Breaker | Verified | `cheapest`/`fastest`/`best` policies, `3s/8s/12s` timeouts, CB trips on `429`/`5xx`/timeout, `X-Tomato-Chaos` |
| **M3** | Atomic INR Budgets & RPM | Verified | Redis Lua `micro_inr` (`bigint`), cold-key `HSETNX` hydration, full refund on total failure, `429` envelopes |
| **M4** | 2-Tier Semantic Cache | Verified | L1 Redis exact hash + L2 `pgvector` HNSW (`vector(384)`, `hnsw.iterative_scan`), tenant-isolated, emits hit traces |
| **M5+B3** | EN/HI/Hinglish Guardrails | Verified | Devanagari normalization, Aadhaar `[2-9]` + Verhoeff, PAN/Phone/Email/UPI, output scrub, 1-retry JSON repair |
| **M6** | Prompt Registry & Evals | Verified | Versioned templates, Redis Pub/Sub + 30s TTL fallback, v1 vs v2 runner, `refusal_count` zero-div guard |
| **M7** | Async Observability | Verified | Bounded non-blocking queue -> Redis Streams `XADD` -> lifespan `XREADGROUP` worker (`1s->10s` backoff) + DLQ |
| **M8** | Tomato Refund Agent | Verified | Calls only `/v1/chat/completions`, Mock Orders DB + Hybrid RAG (`BM25` + `vector(384)` + RRF + safety filter) |
| **G1** | Dark-Mode Control Plane | Verified | Next.js 15 (`apps/web`): Overview (1-click Demo + Copy-`curl`), Teams/Keys, Routing & A/B, Prompts/Evals, Traces, Refund Agent, MCP |
| **G2** | 50-SSE Load Test | Verified | `scripts/load_test.py` (`Server-Timing: gw, embed, upstream`) |
| **G3** | Shadow Traffic | Verified | Async post-response mirror; skips Lua budget deduction and cache writes under a separate daily cap |
| **B1** | FastMCP Server (`/mcp`) | Verified | `services/mcp/server.py` + `POST /mcp` JSON-RPC (`top_spending_teams`, `get_provider_health`, `get_cache_stats`, `search_redacted_traces`, `compare_eval_runs`, `recent_guardrail_blocks`) |
| **B2** | A/B Routing + z-test | Verified | Weighted split + deterministic `team_id:session_or_prompt` hash + two-sample z-test & p-value |

---

## Live Load Test (`scripts/load_test.py`)

Command:
```bash
python scripts/load_test.py --url https://tomato-gateway-261859968043.asia-south1.run.app --concurrency 50 --out scripts/load_test_live.json
```

Measured output (`scripts/load_test_live.json`, Cloud Run `asia-south1` + Redis Cloud `asia-south1` + Supabase `pgvector 0.8.2` + Groq `openai/gpt-oss-20b`):
- **Concurrency:** `50` simultaneous SSE streams (`50/50` HTTP `200`, `0` errors)
- **Gateway Overhead (`Server-Timing: gw`):** `p50 = 8.73 ms`, `p95 = 32.50 ms`, `p99 = 37.53 ms`
- **SSE TTFB:** `p50 = 1506.61 ms`, `p95 = 1913.96 ms`, `p99 = 1936.43 ms`

---

## Repository Structure

```text
├── apps/web/                 # Next.js 15 dark-mode Control Plane (7 tabs)
├── infra/
│   ├── docker-compose.yml    # Local Redis 7 + pgvector/pgvector:pg17
│   └── migrations/           # 001_init.sql (teams, traces, semantic_cache, prompts, orders)
├── scripts/                  # load_test.py, seed_demo.py, secret_scan.py, verify_live.py
├── services/
│   ├── agent/                # Tomato Refund Agent + Hybrid BM25/pgvector RRF retriever
│   ├── evals/                # Prompt Registry + EvalRunner
│   ├── gateway/              # FastAPI hot path, router, CB FSM, Redis Lua, cache, guardrails, A/B, shadow
│   ├── mcp/                  # FastMCP intelligence server (read-only Postgres + trace queries)
│   └── worker/               # Redis Streams XREADGROUP consumer + Postgres batch writer + DLQ
└── tests/                    # 52 unit & integration tests (M1-M8, G3, B1-B3)
```

---

## Quickstart (Local)

```bash
cp .env.example .env
# Populate GROQ_API_KEY, OPENROUTER_API_KEY (or GEMINI_API_KEY), DATABASE_URL, REDIS_URL
docker compose -f infra/docker-compose.yml up -d
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"
.venv/Scripts/python.exe -m pytest -v tests/
.venv/Scripts/python.exe -m uvicorn services.gateway.main:app --port 8000
```

Frontend (`apps/web`):
```bash
cd apps/web && npm install && npm run dev
```

### Eval & Health Contract (`ENABLE_EVAL_HOOKS=true`)
- `GET /api/eval/providers` -> returns configured providers matching `X-Tomato-Chaos: fail-provider=<name>`
- `POST /api/eval/team` -> mints a show-once `api_key` (`tmt_...`), guarded by per-IP RPM and `GLOBAL_EVAL_DAILY_CAP_INR`
- `GET /health?deep=true` (alias `/api/health?deep=true`) -> verifies Postgres, Redis, `redis_mode` (`enforcing` vs `degraded_fail_open`), and Circuit Breaker states

---

## FastMCP Demo Query
`"which team spent the most yesterday?"` -> invokes `top_spending_teams(window="yesterday")` in [services/mcp/server.py](./services/mcp/server.py) and returns ranked INR spend and request counts.

---

## Documentation & Logs
- [ARCHITECTURE.md](./ARCHITECTURE.md) — System diagrams, hot-path latency budget, Redis Lua & SQL specs, 10x failure matrix
- [AI_USAGE_LOG.md](./AI_USAGE_LOG.md) — Transparent log of AI-generated scaffolding vs. human architecture and debugging
- [WALKTHROUGH_PREP.md](./WALKTHROUGH_PREP.md) — Defense notes on hot-path boundaries, caching, and 10x scaling
