from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: Literal["system", "user", "assistant", "tool"]
    content: str | list[dict[str, Any]] | None = None
    name: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = "auto"
    messages: list[ChatMessage] = Field(..., min_length=1)
    temperature: float | None = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=1024, ge=1, le=32768)
    stream: bool = False
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    response_format: dict[str, Any] | None = None
    stream_options: dict[str, Any] | None = None
    user: str | None = None


class EvalTeamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=64)
    rpm: int = Field(default=60, ge=1, le=600)
    budget_inr: float = Field(default=50.0, ge=0.0, le=250.0)
    token_budget: int = Field(default=1_000_000, ge=100, le=50_000_000)
    blocked_topics: list[str] = Field(default_factory=list, max_length=25)
    routing_policy: Literal["cheapest", "fastest", "best"] = "cheapest"


class EvalTeamResponse(BaseModel):
    team_id: str
    api_key: str
    key_prefix: str
    rpm: int
    budget_inr: float
    blocked_topics: list[str]
    routing_policy: str


class ProvidersResponse(BaseModel):
    providers: list[str]


class TeamRecord(BaseModel):
    id: str
    name: str
    api_key_hash: str
    key_prefix: str
    rpm_limit: int = 60
    token_budget: int = 1_000_000
    budget_micro_inr: int = 100_000_000
    spent_micro_inr: int = 0
    routing_policy: Literal["cheapest", "fastest", "best"] = "cheapest"
    ab_config: dict[str, Any] = Field(default_factory=dict)
    shadow_config: dict[str, Any] = Field(default_factory=dict)
    blocked_topics: list[str] = Field(default_factory=list)
    is_eval_team: bool = False
