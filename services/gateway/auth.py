from __future__ import annotations

import hashlib
import secrets
import time
from typing import Any

import orjson

from services.gateway.schemas import TeamRecord


def _parse_jsonb(val: Any) -> dict[str, Any]:
    if not val:
        return {}
    if isinstance(val, str):
        parsed = orjson.loads(val)
        return dict(parsed) if isinstance(parsed, dict) else {}
    return dict(val)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def extract_key_prefix(raw_key: str) -> str:
    return raw_key[:12] if len(raw_key) >= 12 else raw_key


def generate_api_key() -> tuple[str, str, str]:
    token = f"tmt_{secrets.token_urlsafe(24)}"
    return token, extract_key_prefix(token), hash_api_key(token)


class TeamStore:
    """Thread/async-safe team key store with short-TTL in-memory cache + Postgres backing."""

    def __init__(self, db_pool: Any = None, cache_ttl_sec: float = 30.0) -> None:
        self._db_pool = db_pool
        self._cache_ttl_sec = cache_ttl_sec
        self._by_hash: dict[str, tuple[TeamRecord, float]] = {}
        self._by_id: dict[str, TeamRecord] = {}

    def put_local(self, team: TeamRecord) -> None:
        self._by_hash[team.api_key_hash] = (team, time.monotonic() + self._cache_ttl_sec)
        self._by_id[team.id] = team

    async def get_by_api_key(self, raw_key: str) -> TeamRecord | None:
        key_hash = hash_api_key(raw_key)
        cached = self._by_hash.get(key_hash)
        if cached is not None:
            team, expires_at = cached
            if time.monotonic() < expires_at or self._db_pool is None:
                return team

        if self._db_pool is None:
            return None

        row = await self._db_pool.fetchrow(
            """
            SELECT id::text, name, api_key_hash, key_prefix, rpm_limit, token_budget,
                   budget_micro_inr, spent_micro_inr, routing_policy,
                   ab_config, shadow_config, blocked_topics, is_eval_team
            FROM teams
            WHERE api_key_hash = $1
            """,
            key_hash,
        )
        if row is None:
            return None

        team = TeamRecord(
            id=row["id"],
            name=row["name"],
            api_key_hash=row["api_key_hash"],
            key_prefix=row["key_prefix"],
            rpm_limit=row["rpm_limit"],
            token_budget=row["token_budget"],
            budget_micro_inr=row["budget_micro_inr"],
            spent_micro_inr=row["spent_micro_inr"],
            routing_policy=row["routing_policy"],
            ab_config=_parse_jsonb(row["ab_config"]),
            shadow_config=_parse_jsonb(row["shadow_config"]),
            blocked_topics=list(row["blocked_topics"] or []),
            is_eval_team=bool(row["is_eval_team"]),
        )
        self.put_local(team)
        return team

    async def create_team(self, team: TeamRecord) -> TeamRecord:
        self.put_local(team)
        if self._db_pool is not None:
            await self._db_pool.execute(
                """
                INSERT INTO teams (
                    id, name, api_key_hash, key_prefix, rpm_limit, token_budget,
                    budget_micro_inr, spent_micro_inr, routing_policy,
                    ab_config, shadow_config, blocked_topics, is_eval_team
                ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11::jsonb, $12, $13)
                """,
                team.id,
                team.name,
                team.api_key_hash,
                team.key_prefix,
                team.rpm_limit,
                team.token_budget,
                team.budget_micro_inr,
                team.spent_micro_inr,
                team.routing_policy,
                orjson.dumps(team.ab_config).decode("utf-8"),
                orjson.dumps(team.shadow_config).decode("utf-8"),
                team.blocked_topics,
                team.is_eval_team,
            )
        return team

    async def list_teams(self) -> list[TeamRecord]:
        if self._db_pool is None:
            return list(self._by_id.values())
        rows = await self._db_pool.fetch(
            """
            SELECT id::text, name, api_key_hash, key_prefix, rpm_limit, token_budget,
                   budget_micro_inr, spent_micro_inr, routing_policy,
                   ab_config, shadow_config, blocked_topics, is_eval_team
            FROM teams
            ORDER BY created_at DESC
            LIMIT 100
            """
        )
        out: list[TeamRecord] = []
        for row in rows:
            t = TeamRecord(
                id=row["id"],
                name=row["name"],
                api_key_hash=row["api_key_hash"],
                key_prefix=row["key_prefix"],
                rpm_limit=row["rpm_limit"],
                token_budget=row["token_budget"],
                budget_micro_inr=row["budget_micro_inr"],
                spent_micro_inr=row["spent_micro_inr"],
                routing_policy=row["routing_policy"],
                ab_config=_parse_jsonb(row["ab_config"]),
                shadow_config=_parse_jsonb(row["shadow_config"]),
                blocked_topics=list(row["blocked_topics"] or []),
                is_eval_team=bool(row["is_eval_team"]),
            )
            self.put_local(t)
            out.append(t)
        return out
