# Tomato AI Platform — Autonomous Goal Tracker

**Deadline:** Sat 26 Dec 2026, 11:59 PM IST (27 Dec = hotfix buffer)  
**Live Uptime Target:** Through 31 Jan 2027 (incognito-accessible)

## Schedule & Milestones

### Day 1 (22 Dec 2026) — Foundation, DB DDL, M1–M3, Eval Hooks
- [x] Fresh git repository initialized after 21 Dec 2026 00:00 IST (`tomato-ai-platform`)
- [x] `infra/migrations/001_init.sql` (`vector(384)`, `budget_micro_inr` `bigint`, `hnsw.iterative_scan`, `policy_docs`)
- [x] **M1 · Gateway:** Async FastAPI + `orjson` + pooled `httpx.AsyncClient` + SHA-256 team keys + OpenAI `/v1/chat/completions` (sync, SSE, tools, `json_schema`)
- [x] **M2 · Routing & Resilience:** `cheapest`/`fastest`/`best` policies, fallback chain, `3s/8s/12s` timeouts, Circuit Breaker (`CLOSED`/`OPEN`/`HALF_OPEN`, trips only on `429`/`5xx`/timeout, mirrored to Redis), `X-Tomato-Chaos: fail-provider=<name>`
- [x] **M3 · Budgets & Rate Limits:** Atomic Redis Lua (`reserve_budget.lua` & `reconcile_budget.lua` in `micro_inr` `bigint`), cold-key `missing` -> Postgres hydration, full refund on all-provider failure, crisp `429` envelopes
- [x] Eval Hooks: `POST /api/eval/team` + `GET /api/eval/providers` + `/api/health?deep=true`
- [x] Day 1 `pytest` suite passing (`5 passed` in `tests/test_day1_gateway.py`) | [ ] live Groq/Gemini `include_usage` check (pending API keys in `.env`)

### Day 2 (23 Dec 2026) — M4 Semantic Cache, M5 + Bonus 3 Guardrails, M7 Observability
- [x] **M4 · Semantic Cache:** L1 Redis exact hash + L2 `pgvector` HNSW (`vector(384)` via `fastembed` `intfloat/multilingual-e5-small`), `hnsw.iterative_scan = 'relaxed_order'`, anti-poisoning bypasses, `model`/`max_tokens`/`response_format_hash` key scope, complete cache-hit trace emission
- [x] **M5 + Bonus 3 · Guardrails:** English + Hindi/Hinglish PII redaction (Devanagari digit normalization + Aadhaar `[2-9]` + Verhoeff checksum + PAN + phone + email + UPI), output PII scrubbing before trace persistence, blocked-topics policy check, 1-retry JSON-schema repair
- [x] **M7 · Observability:** Non-blocking Redis Streams `XADD` + bounded queue fallback, lifespan `XREADGROUP` worker + DLQ + batch Postgres `INSERT` (`9 passed` in `pytest`)

### Day 3 (24 Dec 2026) — M6 Evals, M8 Refund Agent, G3 Shadow, Bonus 1 & 2
- [x] **M6 · Prompt Registry & Evals:** Versioned templates, zero-deploy promotion (Pub/Sub + 30s TTL fallback), eval runner v1 vs v2 (`refusal_count`, zero-div guard, cross-provider LLM-as-judge)
- [x] **M8 · Reference App:** Tomato Refund-Resolution Agent (calls ONLY `/v1/chat/completions`), Mock Orders DB + Hybrid RAG (`BM25` + `pgvector` + RRF + rerank + safety filter)
- [x] **G3 · Shadow Traffic:** Async post-response shadow mirror, isolated from Lua budget & cache writes
- [x] **Bonus 1 · MCP Server:** `services/mcp` (`MCPServer`/`FastMCP`) with 5 read-only analytics tools
- [x] **Bonus 2 · A/B Routing:** Weighted traffic split + sticky session hash + z-test/p-value comparison (`12 passed` in `pytest`)

### Day 4 (25 Dec 2026) — G1 Admin UI, G2 Load Test, Full Test & Security Audit
- [x] **G1 · Admin UI:** Next.js dark-mode control plane (Teams/Keys, Budgets, Routing/A/B, Prompts, Evals, Live Trace Inspector, Shadow Compare, Refund Agent Playground)
- [x] **G2 · Load Test:** `scripts/load_test.py` (50 concurrent SSE streams, `Server-Timing: gw, embed, upstream`) — measured `p50=1.32 ms`, `p95=2.14 ms`, `p99=69.84 ms` (`50/50` success)
- [x] Full `pytest` suite (`12 passed`) + secret/PII scan across git history (`0 leaked tokens`)

### Day 5 (26 Dec 2026) — Live Deployment, Smoke Suite, Final Docs
- [ ] Deploy backend/worker/MCP + Next.js + Supabase + Upstash (10-min `/api/health?deep=true` cron ping)
- [ ] Run `scripts/verify_live.py` against public URL (incognito)
- [ ] Finalize `README.md`, `ARCHITECTURE.md`, `WALKTHROUGH_PREP.md`, and 600-char submission blurb
