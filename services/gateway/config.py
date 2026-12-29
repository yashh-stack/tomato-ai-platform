from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # App
    app_name: str = "Tomato AI Gateway"
    environment: str = "development"
    cors_allow_origins: str = "*"

    # Providers
    groq_api_key: str = ""
    gemini_api_key: str = ""
    openrouter_api_key: str = ""

    groq_base_url: str = "https://api.groq.com/openai/v1"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # Persistence
    database_url: str = ""
    redis_url: str = ""

    # Timeouts (Patch 5)
    connect_timeout_sec: float = 3.0
    ttfb_timeout_sec: float = 8.0
    non_stream_timeout_sec: float = 12.0

    # Circuit Breaker
    cb_failure_threshold: int = 5
    cb_window_sec: float = 30.0
    cb_cooldown_sec: float = 30.0

    # Billing & Eval Hooks (Patch 2 & 6)
    inr_per_usd: float = 85.0
    enable_eval_hooks: bool = True
    global_eval_daily_cap_inr: float = 250.0
    eval_team_ip_rpm: int = 20
    shadow_daily_cap_inr: float = 50.0

    # Semantic Cache & Embeddings (Patch 1 & 4)
    semantic_cache_threshold: float = 0.94
    semantic_cache_ttl_seconds: int = 86400
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"

    # Admin & Production Hardening
    admin_secret_token: str = "dev-admin-secret"
    require_admin_auth: bool = False
    budget_fail_closed: bool = False


# Micro-INR cost per 1M tokens (1 INR = 1_000_000 micro_inr)
# Derived from public provider pricing * INR_PER_USD (85.0).
MODEL_PRICING_MICRO_INR_PER_1M: dict[str, tuple[int, int]] = {
    # model_id: (input_micro_inr_per_1m, output_micro_inr_per_1m)
    "llama-3.1-8b-instant": (4_250_000, 6_800_000),       # ~$0.05 / $0.08 per 1M
    "llama-3.3-70b-versatile": (50_150_000, 67_150_000),  # ~$0.59 / $0.79 per 1M
    "gemini-2.5-flash": (12_750_000, 51_000_000),         # ~$0.15 / $0.60 per 1M
    "openai/gpt-oss-20b": (8_500_000, 25_500_000),
    "openai/gpt-oss-120b": (12_750_000, 51_000_000),
    "meta-llama/llama-3.1-8b-instruct": (4_250_000, 6_800_000),
    "meta-llama/llama-3.3-70b-instruct": (50_150_000, 67_150_000),
}


def compute_cost_micro_inr(model: str, tokens_in: int, tokens_out: int) -> int:
    in_rate, out_rate = MODEL_PRICING_MICRO_INR_PER_1M.get(model, (15_000_000, 45_000_000))
    cost = (tokens_in * in_rate + tokens_out * out_rate) // 1_000_000
    return max(cost, 1 if (tokens_in + tokens_out) > 0 else 0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
