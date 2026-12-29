from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from services.gateway.schemas import TeamRecord

# Atomic integer billing & RPM check in micro_inr (1 INR = 1_000_000 micro_inr).
# KEYS[1] = tomato:rpm:{key_prefix}:{minute_bucket}
# KEYS[2] = tomato:budget:{team_id}
# ARGV[1] = rpm_limit (int)
# ARGV[2] = est_cost_micro_inr (int)
# ARGV[3] = est_tokens (int)
# ARGV[4] = rpm_ttl_sec (int, e.g. 120)
# Returns:
#   {1, "ok", 0} on success
#   {0, "missing", 0} if budget hash is cold/missing in Redis (caller hydrates via HSETNX)
#   {0, "rate_limit_exceeded", retry_after} on RPM exceed
#   {0, "insufficient_quota", 0} on INR or token budget exceed
RESERVE_BUDGET_LUA = """
local rpm_key = KEYS[1]
local budget_key = KEYS[2]

local rpm_limit = tonumber(ARGV[1])
local est_cost = tonumber(ARGV[2])
local est_tokens = tonumber(ARGV[3])
local rpm_ttl = tonumber(ARGV[4])

if redis.call("EXISTS", budget_key) == 0 then
    return {0, "missing", 0}
end

local current_rpm = tonumber(redis.call("GET", rpm_key) or "0")
if current_rpm + 1 > rpm_limit then
    local ttl = redis.call("TTL", rpm_key)
    if ttl < 1 then ttl = 60 end
    return {0, "rate_limit_exceeded", ttl}
end

local budget_micro = tonumber(redis.call("HGET", budget_key, "budget_micro_inr") or "0")
local spent_micro = tonumber(redis.call("HGET", budget_key, "spent_micro_inr") or "0")
if spent_micro + est_cost > budget_micro then
    return {0, "insufficient_quota", 0}
end

local token_budget = tonumber(redis.call("HGET", budget_key, "token_budget") or "0")
local tokens_used = tonumber(redis.call("HGET", budget_key, "tokens_used") or "0")
if tokens_used + est_tokens > token_budget then
    return {0, "insufficient_quota", 0}
end

local new_rpm = redis.call("INCR", rpm_key)
if new_rpm == 1 then
    redis.call("EXPIRE", rpm_key, rpm_ttl)
end

redis.call("HINCRBY", budget_key, "spent_micro_inr", est_cost)
redis.call("HINCRBY", budget_key, "tokens_used", est_tokens)
return {1, "ok", 0}
"""

# Reconcile post-call (or refund est_cost when actual=0 on total failure)
# KEYS[1] = tomato:budget:{team_id}
# ARGV[1] = delta_micro_inr (actual_cost - est_cost, can be negative)
# ARGV[2] = delta_tokens (actual_tokens - est_tokens, can be negative)
RECONCILE_BUDGET_LUA = """
local budget_key = KEYS[1]
if redis.call("EXISTS", budget_key) == 0 then
    return 0
end
local delta_cost = tonumber(ARGV[1])
local delta_tokens = tonumber(ARGV[2])

local new_spent = redis.call("HINCRBY", budget_key, "spent_micro_inr", delta_cost)
if new_spent < 0 then
    redis.call("HSET", budget_key, "spent_micro_inr", 0)
end

local new_tokens = redis.call("HINCRBY", budget_key, "tokens_used", delta_tokens)
if new_tokens < 0 then
    redis.call("HSET", budget_key, "tokens_used", 0)
end
return 1
"""


@dataclass
class BudgetReservation:
    allowed: bool
    reason: str
    retry_after: int
    est_cost_micro_inr: int
    est_tokens: int


class BudgetEnforcer:
    """Atomic Redis Lua RPM + micro-INR + token budget enforcer with lazy DB hydration."""

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client
        self._reserve_script: Any = None
        self._reconcile_script: Any = None
        self.mode: str = "enforcing" if redis_client is not None else "degraded_fail_open"

    def _ensure_scripts(self) -> None:
        if self._reserve_script is None and self._redis is not None:
            self._reserve_script = self._redis.register_script(RESERVE_BUDGET_LUA)
            self._reconcile_script = self._redis.register_script(RECONCILE_BUDGET_LUA)

    async def hydrate_team(self, team: TeamRecord) -> None:
        if self._redis is None:
            return
        budget_key = f"tomato:budget:{team.id}"
        try:
            # Single HSETNX or pipelined hydration; falls back gracefully on Redis quota errors
            pipe = self._redis.pipeline()
            pipe.hsetnx(budget_key, "budget_micro_inr", team.budget_micro_inr)
            pipe.hsetnx(budget_key, "spent_micro_inr", team.spent_micro_inr)
            pipe.hsetnx(budget_key, "token_budget", team.token_budget)
            pipe.hsetnx(budget_key, "tokens_used", 0)
            await pipe.execute()
        except Exception:
            pass

    async def reserve(
        self,
        team: TeamRecord,
        minute_bucket: int,
        est_cost_micro_inr: int,
        est_tokens: int,
        *,
        fail_closed: bool = False,
    ) -> BudgetReservation:
        if self._redis is None:
            if fail_closed:
                self.mode = "fail_closed_unavailable"
                return BudgetReservation(False, "budget_backend_unavailable", 5, est_cost_micro_inr, est_tokens)
            return BudgetReservation(True, "ok", 0, est_cost_micro_inr, est_tokens)

        self._ensure_scripts()
        rpm_key = f"tomato:rpm:{team.key_prefix}:{minute_bucket}"
        budget_key = f"tomato:budget:{team.id}"

        try:
            res = await self._reserve_script(
                keys=[rpm_key, budget_key],
                args=[team.rpm_limit, est_cost_micro_inr, est_tokens, 120],
            )
            ok = int(res[0]) == 1
            reason = res[1].decode("utf-8") if isinstance(res[1], bytes) else str(res[1])
            retry_after = int(res[2])

            if not ok and reason == "missing":
                await self.hydrate_team(team)
                res = await self._reserve_script(
                    keys=[rpm_key, budget_key],
                    args=[team.rpm_limit, est_cost_micro_inr, est_tokens, 120],
                )
                ok = int(res[0]) == 1
                reason = res[1].decode("utf-8") if isinstance(res[1], bytes) else str(res[1])
                retry_after = int(res[2])

            self.mode = "enforcing"
            return BudgetReservation(ok, reason, retry_after, est_cost_micro_inr, est_tokens)
        except Exception:
            if fail_closed:
                self.mode = "fail_closed_unavailable"
                return BudgetReservation(False, "budget_backend_unavailable", 5, est_cost_micro_inr, est_tokens)
            # Fail-open to allow request if Redis is unavailable/quota-exceeded
            self.mode = "degraded_fail_open"
            return BudgetReservation(True, "ok", 0, est_cost_micro_inr, est_tokens)

    async def reconcile(
        self,
        team_id: str,
        est_cost_micro_inr: int,
        est_tokens: int,
        actual_cost_micro_inr: int,
        actual_tokens: int,
    ) -> None:
        if self._redis is None:
            return
        self._ensure_scripts()
        budget_key = f"tomato:budget:{team_id}"
        delta_cost = actual_cost_micro_inr - est_cost_micro_inr
        delta_tokens = actual_tokens - est_tokens
        if delta_cost == 0 and delta_tokens == 0:
            return
        try:
            await self._reconcile_script(keys=[budget_key], args=[delta_cost, delta_tokens])
        except Exception:
            pass
