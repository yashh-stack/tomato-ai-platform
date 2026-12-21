-- Tomato AI Platform — Core Schema (001_init.sql)
-- Requires PostgreSQL 15+ with pgvector extension

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- 1. Teams & API Keys (SHA-256 hashed, prefix lookup, micro-INR integer billing)
CREATE TABLE IF NOT EXISTS teams (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    api_key_hash TEXT NOT NULL UNIQUE,
    key_prefix TEXT NOT NULL,
    rpm_limit INTEGER NOT NULL DEFAULT 60,
    token_budget BIGINT NOT NULL DEFAULT 1000000,
    budget_micro_inr BIGINT NOT NULL DEFAULT 100000000, -- 100.00 INR (1 INR = 1_000_000 micro_inr)
    spent_micro_inr BIGINT NOT NULL DEFAULT 0,
    routing_policy TEXT NOT NULL DEFAULT 'cheapest' CHECK (routing_policy IN ('cheapest', 'fastest', 'best')),
    ab_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    shadow_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    blocked_topics TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    is_eval_team BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_teams_key_prefix ON teams (key_prefix);

-- 2. Versioned Prompt Templates
CREATE TABLE IF NOT EXISTS prompts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    template TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (name, version)
);

CREATE INDEX IF NOT EXISTS idx_prompts_active ON prompts (name, status) WHERE status = 'active';

-- 3. Semantic Cache (L2 pgvector, 384-dim intfloat/multilingual-e5-small)
CREATE TABLE IF NOT EXISTS semantic_cache (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    team_id UUID NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
    model_policy TEXT NOT NULL,
    effective_model TEXT NOT NULL,
    prompt_version INTEGER NOT NULL DEFAULT 1,
    max_tokens INTEGER NOT NULL DEFAULT 0,
    response_format_hash TEXT NOT NULL DEFAULT '',
    query_hash TEXT NOT NULL,
    query_text TEXT NOT NULL,
    response_json JSONB NOT NULL,
    embedding vector(384) NOT NULL,
    ttl_seconds INTEGER NOT NULL DEFAULT 86400,
    expires_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_semantic_cache_scope
    ON semantic_cache (team_id, model_policy, effective_model, prompt_version, max_tokens, response_format_hash, expires_at);

CREATE INDEX IF NOT EXISTS idx_semantic_cache_hnsw
    ON semantic_cache USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- 4. Observability Traces (Cold-path persisted by worker)
CREATE TABLE IF NOT EXISTS traces (
    trace_id UUID PRIMARY KEY,
    session_id TEXT,
    team_id UUID REFERENCES teams(id) ON DELETE SET NULL,
    route TEXT NOT NULL,
    policy TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    ab_variant TEXT,
    shadow BOOLEAN NOT NULL DEFAULT FALSE,
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_micro_inr BIGINT NOT NULL DEFAULT 0,
    saved_micro_inr BIGINT NOT NULL DEFAULT 0,
    latency_ms REAL NOT NULL DEFAULT 0,
    gateway_overhead_ms REAL NOT NULL DEFAULT 0,
    embed_ms REAL NOT NULL DEFAULT 0,
    upstream_ms REAL NOT NULL DEFAULT 0,
    ttfb_ms REAL NOT NULL DEFAULT 0,
    cache_hit BOOLEAN NOT NULL DEFAULT FALSE,
    fallback_used BOOLEAN NOT NULL DEFAULT FALSE,
    fallback_chain TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    pii_redacted_count INTEGER NOT NULL DEFAULT 0,
    schema_repaired BOOLEAN NOT NULL DEFAULT FALSE,
    guardrail_blocked BOOLEAN NOT NULL DEFAULT FALSE,
    status INTEGER NOT NULL,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_traces_team_created ON traces (team_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_created ON traces (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_session ON traces (session_id) WHERE session_id IS NOT NULL;

-- 5. Eval Datasets, Runs & Results (M6)
CREATE TABLE IF NOT EXISTS eval_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    prompt_name TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    model TEXT NOT NULL,
    total_items INTEGER NOT NULL DEFAULT 0,
    valid_items INTEGER NOT NULL DEFAULT 0,
    refusal_count INTEGER NOT NULL DEFAULT 0,
    accuracy REAL NOT NULL DEFAULT 0,
    faithfulness REAL NOT NULL DEFAULT 0,
    p50_ms REAL NOT NULL DEFAULT 0,
    p95_ms REAL NOT NULL DEFAULT 0,
    total_cost_micro_inr BIGINT NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS eval_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id UUID NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    input_text TEXT NOT NULL,
    expected_text TEXT NOT NULL,
    output_text TEXT NOT NULL,
    refused BOOLEAN NOT NULL DEFAULT FALSE,
    correct BOOLEAN NOT NULL DEFAULT FALSE,
    faithfulness_score REAL NOT NULL DEFAULT 0,
    latency_ms REAL NOT NULL DEFAULT 0,
    cost_micro_inr BIGINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Tomato Refund-Resolution Agent Mock DB + Hybrid RAG Policy Docs (M8)
CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    restaurant_name TEXT NOT NULL,
    items_json JSONB NOT NULL,
    total_inr NUMERIC(10, 2) NOT NULL,
    promised_delivery_mins INTEGER NOT NULL,
    actual_delivery_mins INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS order_issues (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    issue_type TEXT NOT NULL, -- 'cold_food', 'missing_item', 'late_delivery', 'spilled'
    severity TEXT NOT NULL,
    reported_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS refund_ledger (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id TEXT NOT NULL REFERENCES orders(order_id) ON DELETE CASCADE,
    amount_inr NUMERIC(10, 2) NOT NULL,
    reason TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    trace_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS policy_docs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    content TEXT NOT NULL,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', title || ' ' || content)) STORED,
    embedding vector(384) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_policy_docs_tsv ON policy_docs USING gin (tsv);
CREATE INDEX IF NOT EXISTS idx_policy_docs_hnsw ON policy_docs USING hnsw (embedding vector_cosine_ops);
