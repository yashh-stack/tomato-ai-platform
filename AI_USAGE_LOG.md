# AI Usage Log — Tomato AI Platform

Transparent log of AI-assisted engineering vs. human architecture, verification, and debugging for India AI Open Round 2.

| Date (IST) | Module / Milestone | AI-Assisted Execution | Human Architecture, Decisions & Verification |
| :--- | :--- | :--- | :--- |
| 2026-12-22 | Phase 0 & Day 1 Scaffold | Generated monorepo layout, `.gitignore`, `001_init.sql` DDL, and M1–M3 gateway boilerplate | Enforced 8 architectural overrides: local `fastembed` (`vector(384)`), integer `micro_inr` Lua billing, `hnsw.iterative_scan`, `3s/8s/12s` timeouts, CB trip filtering, lifespan worker + `/api/health?deep=true`, shadow isolation, and eval `refusal_count` guard. |
| 2026-12-23 | Day 2: M4, M5+B3, M7 | Implemented `embeddings.py`, `cache.py`, `guardrails.py`, `telemetry.py`, `trace_worker.py` | Verified output-PII anti-poisoning guard (caught mock email in cache test), Verhoeff Aadhaar false-positive guard on order IDs, Devanagari digit normalization, and Redis Streams `XREADGROUP` worker. |
| 2026-12-24 | Day 3: M6, M8, G3, B1, B2 | Implemented `evals/registry.py`, `evals/runner.py`, `agent/rag.py`, `agent/refund_agent.py`, `shadow.py`, `ab_router.py`, `mcp/server.py` | Verified `mcp` 2.x `MCPServer` compatibility, all-refusal eval zero-div guard, Hybrid BM25+Vector RRF safety filter, agent tool loop via `/v1/chat/completions`, and shadow budget isolation. |
| 2026-12-22 | Day 1 Hardening & Audit | Created `AUDIT_DAY1.md`, `docker-compose.yml`, `ci.yml`, `seed_demo.py`, `daily_run.ps1`; upgraded `mcp/server.py` for Postgres | Caught `intfloat/multilingual-e5-small` unsupported in `fastembed`; switched to `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384-dim, `14.76ms` warm). Fixed `ruff` + `mypy` (0 errors in 26 files), removed mock load numbers from `README.md`. |
