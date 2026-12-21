# Tomato AI Platform — 20-Min Walkthrough Defense Cheat Sheet

## Core Thesis
**"LLMs advise; the deterministic state machine decides."** Every hot-path invariant (auth, PII redaction, micro-INR budget reservation, circuit breaking, cache isolation) is enforced deterministically in `< 3 ms` p95 gateway overhead before or around upstream LLM calls.

---

## Top 4 Interview Questions & Crisp Answers

1. **How do you guarantee trace persistence never slows down SSE Time-To-First-Byte (TTFB)?**
   - The gateway never writes to Postgres on the request path. It calls `telemetry.emit_nowait()` into a bounded `asyncio.Queue(maxsize=10_000)` (shedding telemetry under extreme backpressure rather than stalling client bytes). A background flusher `XADD`s to `tomato:traces`, and `TraceWorker` (`XREADGROUP`) batch-inserts into Postgres asynchronously.

2. **How do you prevent Semantic Cache poisoning across tenants or dynamic queries?**
   - L1 SHA-256 keys and L2 `pgvector` queries strictly scope by `(team_id, model_policy, effective_model, prompt_version, max_tokens, response_format_hash, expires_at > NOW())` using `SET LOCAL hnsw.iterative_scan = 'relaxed_order'`.
   - Requests with `tools`, `temperature > 0.3`, temporal/account keywords, `X-Tomato-No-Cache: true`, or PII (input or output) bypass caching completely. Cosine threshold `0.94` prevents entity-swap collisions.

3. **How do you enforce INR budgets atomically under concurrent streaming requests without floating-point drift?**
   - All balances are `bigint` `micro_inr` (`1 INR = 1_000_000`). `reserve_budget.lua` atomically checks RPM + INR + token budget pre-call (returning `"missing"` on cold keys to trigger `HSETNX` Postgres hydration). Post-call (using `stream_options.include_usage=True` or deterministic `len//4` fallback), `reconcile_budget.lua` adjusts the delta—and refunds `actual=0` if all providers fail.

4. **How do you avoid false positives on Aadhaar redaction and handle Hindi/Hinglish PII?**
   - `guardrails.py` normalizes Devanagari digits (`०-९` -> `0-9`) first, then validates 12-digit Aadhaar candidates with **leading-digit `[2-9]` + Verhoeff checksum**. Mock order IDs (e.g. `123456789012`) fail both checks and remain intact.

---

## Round 1 Gap Remediation Summary
- **Q1 (Cache-hit metrics):** Cache-hit branch explicitly emits complete trace (`cache_hit=true`, `cost_micro_inr=0`, `saved_micro_inr > 0`, `latency_ms`) and increments `tomato:metrics:cache_hits`.
- **Q2 (All-refusal eval edge case):** `EvalRunner` tracks `refusal_count` separately and guards `valid_items == 0` -> returns `0.0` cleanly without `ZeroDivisionError`.
- **Q3 (Hybrid RAG):** `HybridPolicyRetriever` implements `BM25` + `vector(384)` -> `Reciprocal Rank Fusion (RRF)` -> lexical-overlap rerank -> prompt-injection safety filter.
