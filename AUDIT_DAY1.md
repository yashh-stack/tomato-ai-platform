# Day 1 Truth Audit (`AUDIT_DAY1.md`)

**Date:** 2026-12-22 IST  
**Scope:** Full audit of prototype stubs, fallback mocks, unverified metrics, and missing infra in `tomato-ai-platform`.

## Findings (Stubs, Mocks & Gaps Caught)

| File / Area | Finding | Impact | Day 1 Remediation |
| :--- | :--- | :--- | :--- |
| `services/gateway/embeddings.py` | `fastembed` was not installed in `.venv`; `LocalEmbedder` silently fell back to `blake2b` token-hashing instead of real `intfloat/multilingual-e5-small` ONNX `vector(384)`. | Semantic similarity in L2 cache & Hybrid RAG was bag-of-words hashing, not multilingual semantic embeddings. | Install `fastembed`, download & benchmark `intfloat/multilingual-e5-small` ONNX (measure RAM + warm latency), and expose `strict=True` mode so production fails loudly if ONNX fails. |
| `services/gateway/lua_scripts.py` | Tested only against `fakeredis[lua]`, not real Redis `EVALSHA` / Upstash Redis. | Real Redis connection pooling, `EVALSHA` script caching, and `HSETNX` cold-key hydration under concurrency were unverified. | Add `infra/docker-compose.yml` (Redis 7 + pgvector PG17) and verify real `EVALSHA` + `HSETNX` + total-failure refund. |
| `services/gateway/cache.py` | `L2` `pgvector` SQL path (`SET LOCAL hnsw.iterative_scan = 'relaxed_order'`) was never executed against a real Postgres + `pgvector >= 0.8` instance; only in-memory cosine loop ran. | `hnsw.iterative_scan` support and `vector(384)` HNSW index behavior unverified. | Apply `infra/migrations/001_init.sql` on Supabase (`pgvector` version check) and test real SQL L2 queries. |
| `services/gateway/providers.py` | `stream_options.include_usage` and live model IDs (`llama-3.1-8b-instant`, `llama-3.3-70b-versatile`, `gemini-2.5-flash`) were only tested with `MockUpstreamTransport`. | Live provider SSE chunk shapes and `include_usage` behavior unverified. | Prompt user once for `GROQ_API_KEY` + `GEMINI_API_KEY` in `.env` and run live verification script. |
| `services/mcp/server.py` | `top_spending_teams`, `cache_savings_report`, `recent_guardrail_blocks`, `compare_eval_runs` read ONLY from in-memory `telemetry.recent_traces` (`deque(maxlen=500)`) and `_by_id`, ignoring Postgres. | Fails across restarts or standalone MCP invocation (`python -m services.mcp.server`). | Update `services/mcp/server.py` to query Postgres (`DATABASE_URL`) directly when available, with in-memory fallback, and pass an E2E `"which team spent the most yesterday?"` test. |
| `scripts/load_test.py` & `README.md` | `p50=1.32 ms`, `p95=2.14 ms`, `p99=69.84 ms` came from `local_asgi` + `SimTransport` + `FakeRedis` (and `69.84 ms` p99 spike was not diagnosed). | Misleading prototype numbers in `README.md` and submission blurb. | Remove mock numbers from `README.md` until measured against real Redis + Postgres + providers; diagnose p99 spike. |
| `apps/web/*` | 5-file skeleton only; missing `tsconfig.json`, Tailwind config, `node_modules`, and never ran `tsc --noEmit` or `next build`. | Frontend build and E2E flows completely unverified. | Scheduled for full Day 3 rebuild + `tsc` + `next build` + Playwright E2E. |
| `.github/workflows/ci.yml` & `scripts/seed_demo.py` | Missing CI pipeline (`ruff`, `mypy`, `pytest`, `next build`, secret scan) and demo seeder. | No automated quality gate on push. | Add `.github/workflows/ci.yml`, `infra/docker-compose.yml`, and `scripts/seed_demo.py` in Day 1. |
| `.env` | `.env` file does not exist; `GROQ_API_KEY` and `GEMINI_API_KEY` are unset. | Blocks live LLM & `include_usage` verification. | Prompt user once for missing keys. |
