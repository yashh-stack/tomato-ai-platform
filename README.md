# Tomato AI Platform (India AI Open · Round 2 · AI Engineer — Scale)

**Deterministic LLM Gateway, Semantic Cache, EN/HI Guardrails, Prompt Evals, Refund-Resolution Agent, Shadow Traffic, A/B Routing & FastMCP Intelligence.**

> *"LLMs advise; the deterministic state machine decides."*

[![CI](https://github.com/yashh-stack/tomato-ai-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/yashh-stack/tomato-ai-platform/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-black.svg)](https://nextjs.org/)

**Live Control Plane (Incognito Public):** `https://web-five-ruddy-46.vercel.app`  
**Live Gateway API (`asia-south1`):** `https://tomato-gateway-261859968043.asia-south1.run.app` (`GET /api/health?deep=true`)  
**Demo Key (Viewer / Playground):** `tmt_demo_tomato_viewer_key_2026` *(or mint ephemeral key via `POST /api/eval/team`)*

---

## CPU-First Hot-Path & Indian Compliance Architecture

- **Zero-GPU Hot Path (`fastembed` ONNX + Redis Lua):** Local 384-dim `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (`14.76 ms` warm on Hindi query) + atomic integer `micro_inr` Lua billing (`1 INR = 1,000,000 micro_inr`) avoids external embedding RTT/429s and GPU SLM overhead.
- **DPDP Act 2023 & UIDAI PII Minimization:** Pre-provider & pre-log redaction normalizes Devanagari digits (`०-९` → `0-9`), validates Aadhaar `[2-9]` + Verhoeff checksum (zero false positives on order IDs), masks PAN / `+91` phones / UPI handles / emails, and scrubs LLM outputs before trace/cache persistence.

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
| **G1** | Dark-Mode Control Plane | Verified | Next.js 15 (`apps/web`) — Overview (1-click Demo + Copy-curl), Teams/Keys, Routing & A/B, Prompts/Evals, Traces, Refund Agent, MCP |
| **G2** | 50-SSE Load Test | Verified | `scripts/load_test.py` (`Server-Timing: gw, embed, upstream`) |
| **G3** | Shadow Traffic | Verified | Async post-response mirror, skips Lua budget & cache writes under separate daily cap |
| **B1** | FastMCP Server (`/mcp`) | Verified | `services/mcp/server.py` + `POST /mcp` JSON-RPC (`top_spending_teams`, `get_provider_health`, `get_cache_stats`, `search_redacted_traces`, `compare_eval_runs`, `recent_guardrail_blocks`) |
| **B2** | A/B Routing + z-test | Verified | Weighted split + sticky session hash + two-sample z-test & p-value |

---

## G2 Live Load Test (`scripts/load_test.py`)

Command:
```bash
python scripts/load_test.py --url https://tomato-gateway-261859968043.asia-south1.run.app --concurrency 50 --out scripts/load_test_live.json
```

Measured live output (`scripts/load_test_live.json`, Cloud Run `asia-south1` + Redis Cloud `asia-south1` + Supabase `pgvector 0.8.2` + Groq `openai/gpt-oss-20b`):
- **Concurrency:** `50` simultaneous SSE streams (`50/50` HTTP `200`, `0` errors)
- **Gateway Overhead (`Server-Timing: gw`):** `p50 = 8.73 ms`, `p95 = 32.50 ms`, `p99 = 37.53 ms`
- **SSE TTFB:** `p50 = 1506.61 ms`, `p95 = 1913.96 ms`, `p99 = 1936.43 ms`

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
