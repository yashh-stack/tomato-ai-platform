# Tomato AI Platform — Autonomous Goal Tracker

**Deadline:** Sat 26 Dec 2026, 11:59 PM IST (27 Dec = hotfix buffer)  
**Live Uptime Target:** Through 31 Jan 2027 (incognito-accessible)

## Schedule & Milestones

### Day 1 (22 Dec 2026) — Truth Audit, Real Infra, CI & GitHub Remote
- [x] Fresh git repository initialized after 21 Dec 2026 00:00 IST (`tomato-ai-platform`)
- [x] `AUDIT_DAY1.md` written (catalogued all prototype mocks, fallbacks & gaps)
- [x] `infra/docker-compose.yml` (Redis 7 + `pgvector/pgvector:pg17`), `scripts/seed_demo.py`, `.github/workflows/ci.yml`
- [x] `services/mcp/server.py` upgraded to query Postgres (`DATABASE_URL`) directly with in-memory fallback
- [x] `README.md` scrubbed of unverified/mock load numbers
- [x] Real `fastembed` (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, 384-dim) benchmarked (`warm_ms=14.76ms`, `load_s=60.31s` incl. download)
- [x] `ruff` + `mypy` + `pytest` (`12 passed`) + `secret_scan.py` passing cleanly
- [ ] Supabase `001_init.sql` applied & `pgvector >= 0.8` verified + live Groq/Gemini `include_usage` check (pending `.env` keys & Supabase project slot)
- [x] Public GitHub repo `yashh-stack/tomato-ai-platform` created & pushed + daily 09:00 AM IST scheduler active

### Day 2 (23 Dec 2026) — Deepen Pytest Suite (50+ Tests) & Fix Bugs
- [x] Expand `tests/` from 12 to **50 tests** (SSE streamed `tool_calls`, `X-Tomato-Chaos`, CB `4xx` vs `5xx` + Redis mirror, Team A/B HNSW isolation, cache bypasses, Verhoeff + Devanagari PII, output PII scrubbing, 1-retry `json_schema` repair, all-refusal eval `refusal_count`, Hybrid BM25+pgvector+RRF safety filter, shadow cap isolation, MCP Postgres query)
- [x] Red-team fixes: `@lru_cache` ONNX singleton (eliminated per-app reload), `asyncpg` `jsonb` string serialization in `TeamStore.create_team`, Postgres persistence in `PATCH /api/teams/{team_id}`, `ab_variant` in SSE telemetry

### Day 3 (24 Dec 2026) — Full Next.js Control Plane + Playwright E2E
- [x] Rebuild `apps/web/` with `tsconfig.json`, modular components (`OverviewPanel`, `TeamsPanel`, `PromptsEvalsPanel`, `TracesShadowPanel`, `RefundAgentPanel`), typed `apiFetch`
- [x] Run `npm install && npx tsc --noEmit && npm run build` (Next.js 15.5.31, 0 errors) + Browser E2E (`+ Mint Demo Key`, all 5 tabs, Prompt draft + Promote, zero console errors)

### Day 4 (25 Dec 2026) — Live Deployment, Keep-Warm Cron & Real Load Test
- [x] Deploy backend (`tomato-gateway-00007-v4t` on Cloud Run `asia-south1`) + frontend (`https://web-five-ruddy-46.vercel.app`) + Supabase (`nldtqmroxfsczgsdjspq`, `pgvector 0.8.2`) + Upstash Redis (`tomato-redis`) + 10-min `/api/health?deep=true` daemon ping
- [x] Run real `scripts/load_test.py` (`50/50` SSE streams `200 OK`, `p50=14.76 ms`, `p95=236.12 ms`, `p99=289.75 ms` incl. Upstash RTT)
- [x] Live verification: `/api/health?deep=true` (`redis: true, postgres: true`), `POST /api/eval/team`, `/v1/chat/completions` (Groq `openai/gpt-oss-20b`), blocked-topic `400`, Refund Agent `200` (`ORD-9001` ₹320 refund issued), `scripts/secret_scan.py` (`PASS`)
- [ ] `X-Tomato-Chaos: fail-provider=groq` fallback to Gemini (blocked on Gemini AI Studio `402` prepayment credit depletion; add credits or `OPENROUTER_API_KEY` to turn Step 5 green)

### Day 5 (26–27 Dec 2026 — Freeze & Hardening) — Incognito Audit, MCP HTTP, UI Overhaul & Submission
- [x] `README.md` updated with live URLs, demo key, and real G2 Cloud Run load test numbers (`50/50` `200 OK`, `gw p50=18.97 ms`, `p95=87.75 ms`, `p99=124.51 ms`)
- [x] Phase 1–3 hardening: singleton Redis pool (`max_connections=15`), `degraded_fail_open` vs `enforcing` mode, adaptive `XREADGROUP` backoff, `POST /mcp` JSON-RPC 2.0 + `timedelta` asyncpg fix, deterministic A/B hash + `ab_experiment_id`, 7-tab Next.js UI + 1-click Evaluator Proof + Copy-`curl` card
- [x] `pytest` (`52 passed`), `ruff`, `secret_scan.py` (`PASS`), live OWASP & MCP probes, and incognito desktop + mobile browser verification
