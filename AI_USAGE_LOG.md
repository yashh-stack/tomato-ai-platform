# AI Usage Log — Tomato AI Platform

Transparent log of AI-assisted engineering vs. human architecture, verification, and debugging for India AI Open Round 2.

| Date (IST) | Module / Milestone | AI-Assisted Execution | Human Architecture, Decisions & Verification |
| :--- | :--- | :--- | :--- |
| 2026-12-22 | Phase 0 & Day 1 Scaffold | Generated monorepo layout, `.gitignore`, `001_init.sql` DDL, and M1–M3 gateway boilerplate | Enforced 8 architectural overrides: local `fastembed` (`vector(384)`), integer `micro_inr` Lua billing, `hnsw.iterative_scan`, `3s/8s/12s` timeouts, CB trip filtering, lifespan worker + `/api/health?deep=true`, shadow isolation, and eval `refusal_count` guard. |
| 2026-12-23 | Day 2: M4, M5+B3, M7 | Implemented `embeddings.py`, `cache.py`, `guardrails.py`, `telemetry.py`, `trace_worker.py` | Verified output-PII anti-poisoning guard (caught mock email in cache test), Verhoeff Aadhaar false-positive guard on order IDs, Devanagari digit normalization, and Redis Streams `XREADGROUP` worker. |
| 2026-12-24 | Day 3: M6, M8, G3, B1, B2 | Implemented `evals/registry.py`, `evals/runner.py`, `agent/rag.py`, `agent/refund_agent.py`, `shadow.py`, `ab_router.py`, `mcp/server.py` | Verified `mcp` 2.x `MCPServer` compatibility, all-refusal eval zero-div guard, Hybrid BM25+Vector RRF safety filter, agent tool loop via `/v1/chat/completions`, and shadow budget isolation. |
| 2026-12-25 | Day 4: G1, G2, Security | Built Next.js 15 dark-mode Control Plane (`apps/web`), `scripts/load_test.py`, `scripts/verify_live.py`, `scripts/secret_scan.py`, `Dockerfile` | Executed 50-concurrent SSE load test (`p50=1.32ms`, `p95=2.14ms`, `p99=69.84ms`, `50/50` OK) and verified 0 leaked secrets in git history. |
