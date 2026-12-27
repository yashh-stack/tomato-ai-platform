# Tomato AI Platform — System Architecture

## 1. Hot Path vs. Cold/Async Path Boundary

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

---

## 2. Hot-Path Latency Budget

| Stage | Component | Target | Observed / Ceiling | Timeout / Fallback |
| :--- | :--- | :--- | :--- | :--- |
| **Ingress & Auth** | FastAPI + `orjson` + SHA-256 LRU | `0.50 ms` | `< 1.20 ms` | `401` on invalid/missing key |
| **Guardrails** | EN/HI/Hinglish Regex + Verhoeff + Topic | `0.40 ms` | `< 1.00 ms` | `400` on blocked topic |
| **L1 Cache** | Redis exact canonical hash (`GET`) | `1.50 ms` | `< 3.00 ms` | L2 semantic lookup on miss |
| **L2 Embed + ANN** | Local `fastembed` (384-dim) + `pgvector` HNSW | `14.76 ms` | `< 25.00 ms` | Bypass to upstream on miss |
| **Budget & RPM** | Redis Lua `reserve_budget.lua` (`micro_inr`) | `1.50 ms` | `< 4.00 ms` | `429` on quota/RPM; `degraded_fail_open` on Redis outage |
| **Telemetry Tap** | Bounded `asyncio.Queue.put_nowait` | `0.05 ms` | `< 0.15 ms` | Drop oldest on 10k queue full; never blocks SSE |
| **Gateway Total** | `Server-Timing: gw` (50-SSE live `asia-south1`) | **`< 15.0 ms`** | **`8.73 ms` p50 / `32.50 ms` p95** | Upstream `3s` connect / `8s` TTFB / `12s` total |

---

## 3. Circuit Breaker State Machine

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN : "5 failures in 30s\n(ONLY 429, 5xx, timeout)"
    OPEN --> HALF_OPEN : "30s cooldown elapsed"
    HALF_OPEN --> CLOSED : "Single probe 2xx"
    HALF_OPEN --> OPEN : "Probe fails"
```

- **Isolation Rules:** Client errors (`400`, `404`) and single-request `X-Tomato-Chaos: fail-provider=<name>` probes never increment global failure counters.
- **State Mirroring:** Transitions snapshot to Redis so `/health` and FastMCP (`get_provider_health`) stay consistent across workers.

---

## 4. Data Model & Atomic Redis Lua Contract

- **Postgres (`001_init.sql`):**
  - `teams`: `id`, `name`, `api_key_hash` (SHA-256), `key_prefix`, `rpm_limit`, `budget_micro_inr` (`bigint`), `spent_micro_inr` (`bigint`), `routing_policy`, `blocked_topics` (`jsonb`), `ab_config` (`jsonb`).
  - `semantic_cache`: `team_id`, `model_policy`, `effective_model`, `prompt_version`, `max_tokens`, `response_format_hash`, `embedding vector(384)` (HNSW index), `ttl_expires_at`.
  - `traces`: `trace_id`, `session_id`, `team_id`, `provider`, `model`, `ab_variant`, `ab_experiment_id`, `shadow`, `tokens_in`, `tokens_out`, `cost_micro_inr`, `saved_micro_inr`, `latency_ms`, `gateway_overhead_ms`, `cache_hit`, `fallback_used`, `pii_redacted_count`, `schema_repaired`, `guardrail_blocked`, `status`.
  - `policy_docs`: `content`, `tsv tsvector`, `embedding vector(384)` for Hybrid BM25 + dense RRF retrieval.
- **Redis Keys & Lua (`services/gateway/lua_scripts.py`):**
  - `tomato:rpm:{key_prefix}:{minute_bucket}` + `tomato:budget:{team_id}` (`budget_micro_inr`, `spent_micro_inr`, `token_budget`, `tokens_used`).
  - `reserve_budget.lua` returns `missing` on cold keys -> caller lazy-hydrates via pipelined `HSETNX` -> retries atomically.
  - `reconcile_budget.lua` settles `actual - estimated` post-call (or refunds `est_cost` when all providers fail).

---

## 5. Semantic Cache Anti-Poisoning & Recall Safety

- **Local `fastembed` (`vector(384)`):** Runs on CPU without external embedding API latency, billing, or rate limits.
- **HNSW Pre-Filter Safety:** L2 queries set `SET LOCAL hnsw.iterative_scan = 'relaxed_order'` (or exact scan when a team has `< 5,000` cached rows) so `team_id` and metadata filters never return empty recall.
- **Cache Bypass Contract:** Bypassed whenever `tools`/`tool_choice` are set, `temperature > 0.3`, `X-Tomato-No-Cache: true` is present, PII is detected on input/output, or temporal/account keywords (`today`, `now`, `my order`, `order #`, `refund status`) appear.
- **Cosine Threshold (`0.94`):** Captures paraphrases while rejecting entity-swapped queries (*"cold biryani"* vs. *"missing coke"*).

---

## 6. Failure Mode & 10x Bottleneck Matrix

| Failure Mode / Bottleneck | Trigger | Detection | Deterministic Mitigation |
| :--- | :--- | :--- | :--- |
| **Provider 429 / 5xx Cascade** | Upstream rate limit or outage | `httpx` status / `8s` TTFB timeout | Per-provider CB + jittered backoff + fallback (`groq` <-> `openrouter` <-> `gemini`) |
| **Redis Pool / Quota Exhaustion** | Connection cap or monthly cmd limit | `redis.asyncio` exception | Singleton pool (`max_connections=15`), adaptive `XREADGROUP` (`1s->10s`), explicit `degraded_fail_open` status |
| **Postgres Write Lag** | Burst trace volume | Stream lag in `tomato:traces` | `XREADGROUP` batch `INSERT` + DLQ (`tomato:traces:dlq`) off the hot path |
| **Embedding CPU Contention** | High cache-miss burst | `embed_ms` in `Server-Timing` | L1 Redis exact hash short-circuit + executor offload for `fastembed` |
| **JSON Schema Drift** | Model returns invalid JSON | `jsonschema.validate()` failure | Exactly 1 deterministic repair retry passing validation error back to model |

---

## 7. DPDP Act 2023 & UIDAI PII Minimization

- Every prompt and LLM output is scrubbed before hitting `tomato:traces` or `semantic_cache`.
- Aadhaar detection enforces `[2-9]` leading digit + Devanagari normalization (`०-९` -> `0-9`) + Verhoeff checksum so mock order IDs (`ORD-1001`) are never falsely redacted.
- `traces` and `/mcp` tools expose zero raw PII (`pii_redacted_count` and redacted summaries only).
