export interface ProviderCB {
  provider: string;
  state: "CLOSED" | "OPEN" | "HALF_OPEN";
  recent_failures: number;
  cooldown_sec: number;
}

export interface HealthResponse {
  status: string;
  redis_mode?: "enforcing" | "degraded_fail_open";
  providers: Record<string, ProviderCB>;
  deep?: { redis: boolean; postgres: boolean };
}

export interface MetricsResponse {
  total_requests: number;
  cache_hit_rate: number;
  error_rate: number;
  p50_ms: number;
  p95_ms: number;
  total_cost_inr: number;
  total_saved_inr: number;
}

export interface TeamItem {
  id: string;
  name: string;
  key_prefix: string;
  rpm_limit: number;
  budget_inr: number;
  routing_policy: "cheapest" | "fastest" | "best";
  ab_config: Record<string, unknown>;
  shadow_config: Record<string, unknown>;
  blocked_topics: string[];
}

export interface PromptItem {
  id: string;
  name: string;
  version: number;
  template: string;
  status: "draft" | "active" | "archived";
}

export interface EvalRunItem {
  id: string;
  name: string;
  prompt_name: string;
  prompt_version: number;
  model: string;
  total_items: number;
  valid_items: number;
  refusal_count: number;
  accuracy: number;
  faithfulness: number;
  p50_ms: number;
  p95_ms: number;
  total_cost_micro_inr: number;
}

export interface TraceItem {
  trace_id: string;
  session_id?: string | null;
  team_id?: string | null;
  provider: string;
  model: string;
  ab_variant?: string | null;
  shadow?: boolean;
  cache_hit: boolean;
  pii_redacted_count: number;
  schema_repaired: boolean;
  guardrail_blocked: boolean;
  latency_ms: number;
  cost_micro_inr: number;
  status: number;
}

export interface ShadowComparison {
  id: string;
  team_id: string;
  primary_model: string;
  shadow_model: string;
  primary_latency_ms: number;
  shadow_latency_ms: number;
  cost_delta_micro_inr: number;
  similarity: number;
}

export interface ABMetrics {
  variants: Record<
    string,
    {
      count: number;
      mean_latency_ms: number;
      p95_latency_ms: number;
      error_rate: number;
      avg_cost_inr: number;
    }
  >;
  z_score: number;
  p_value: number;
  significant_at_05: boolean;
}

export interface AgentResponse {
  session_id: string;
  answer: string;
  tool_calls: Array<{ tool: string; args: Record<string, unknown>; result: unknown }>;
  trace_ids: string[];
}
