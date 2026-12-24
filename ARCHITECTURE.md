# Tomato AI Platform — Architecture & Design Trade-Offs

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
        CB -->|"Pooled httpx (3s/8s/12s)"| LLM["Groq / Gemini / OpenRouter"]
    end
    GW -.->|"put_nowait -> XADD"| RS[("Redis Stream: tomato:traces")]
    subgraph ColdPath["Cold / Async Path (Zero Client Blocking)"]
        RS -->|"XREADGROUP"| WK["Lifespan TraceWorker + DLQ"]
        WK -->|"Batch INSERT"| PG[("Postgres + pgvector")]
        GW -.->|"create_task"| SH["ShadowRunner (No Budget/Cache Write)"]
    end
```

## 2. Circuit Breaker State Machine

```mermaid
stateDiagram-v2
    [*] --> CLOSED
    CLOSED --> OPEN : "5 failures in 30s\n(ONLY 429, 5xx, timeout)"
    OPEN --> HALF_OPEN : "30s cooldown elapsed"
    HALF_OPEN --> CLOSED : "Single probe 2xx"
    HALF_OPEN --> OPEN : "Probe fails"
```

- **Why `400`/`404` and `X-Tomato-Chaos` never trip the CB:** Client validation errors (`400`) and single-request chaos probes (`X-Tomato-Chaos: fail-provider=<name>`) must not poison global provider availability.

## 3. Semantic Cache Anti-Poisoning & Recall Safety
- **Local `fastembed` (`intfloat/multilingual-e5-small`, `vector(384)`):** Eliminates external embedding API RTT, cost, and `429` failures on the hot path.
- **`hnsw.iterative_scan = 'relaxed_order'`:** Prevents `pgvector` HNSW from returning zero rows when pre-filtering by `team_id`, `model_policy`, `effective_model`, `prompt_version`, `max_tokens`, and `response_format_hash`.
- **Bypass Rules:** `tools`/`tool_choice` present, `temperature > 0.3`, temporal/account keywords (`today|now|my order|order #|refund status`), `X-Tomato-No-Cache: true`, or PII detected on input/output.
- **Cosine Threshold (`0.94`):** Rejects entity-swapped queries (*"cold biryani"* vs *"missing coke"*) while capturing genuine paraphrases.

## 4. 10x Traffic Bottleneck Analysis
1. **Upstream Provider 429/5xx Cascade:** Mitigated by per-provider CB + jittered backoff + multi-provider fallback (`groq` <-> `gemini`).
2. **Redis Pool / Lua Contention:** Mitigated by single `redis.asyncio` pool (`max_connections=100`) and O(1) integer `micro_inr` Lua scripts (`reserve_budget.lua` / `reconcile_budget.lua`).
3. **Embedding CPU Contention:** Mitigated by L1 Redis exact hash short-circuit + executor offload for `fastembed`.
4. **SSE Fan-Out Memory:** Mitigated by zero-copy `orjson` chunk streaming and bounded `10k` telemetry queue.
## 5. CPU-First Economics & DPDP Act 2023 Compliance
- **CPU-First Hot Path:** By running `paraphrase-multilingual-MiniLM-L12-v2` (quantized ONNX, `384-dim`, `14.76 ms` warm) in-process alongside O(1) Redis Lua scripts, the gateway eliminates external embedding API round-trips and GPU inference costs on the hot path.
- **DPDP Act 2023 & UIDAI PII Minimization:**
  - Every prompt and LLM output is scrubbed deterministically before hitting `tomato:traces` or `semantic_cache`.
  - Aadhaar detection enforces `[2-9]` leading digit + Devanagari normalization (`०-९` → `0-9`) + Verhoeff checksum so mock order IDs are never corrupted.
  - Append-only `traces` store zero raw PII (`pii_redacted_count` only).
