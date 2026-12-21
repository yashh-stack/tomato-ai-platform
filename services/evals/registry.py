from __future__ import annotations

import re
import time
import uuid
from typing import Any

from pydantic import BaseModel


class PromptTemplate(BaseModel):
    id: str
    name: str
    version: int
    template: str
    status: str = "draft"  # draft | active | archived


class PromptRegistry:
    """Versioned prompt registry with Redis Pub/Sub invalidation + 30s local TTL fallback."""

    def __init__(self, redis_client: Any = None, db_pool: Any = None, ttl_sec: float = 30.0) -> None:
        self._redis = redis_client
        self._db = db_pool
        self._ttl_sec = ttl_sec
        self._prompts: dict[str, list[PromptTemplate]] = {}
        self._active_cache: dict[str, tuple[PromptTemplate, float]] = {}

    def render(self, template_str: str, variables: dict[str, str]) -> str:
        def _sub(match: re.Match[str]) -> str:
            key = match.group(1).strip()
            return str(variables.get(key, match.group(0)))

        return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _sub, template_str)

    async def create_prompt(self, name: str, template: str, status: str = "draft") -> PromptTemplate:
        versions = self._prompts.setdefault(name, [])
        next_ver = max((p.version for p in versions), default=0) + 1
        if status == "active":
            for p in versions:
                if p.status == "active":
                    p.status = "archived"
        pt = PromptTemplate(id=str(uuid.uuid4()), name=name, version=next_ver, template=template, status=status)
        versions.append(pt)

        if self._db is not None:
            if status == "active":
                await self._db.execute("UPDATE prompts SET status = 'archived' WHERE name = $1 AND status = 'active'", name)
            await self._db.execute(
                "INSERT INTO prompts (id, name, version, template, status) VALUES ($1::uuid, $2, $3, $4, $5)",
                pt.id,
                pt.name,
                pt.version,
                pt.template,
                pt.status,
            )

        if status == "active":
            self._active_cache[name] = (pt, time.monotonic() + self._ttl_sec)
        return pt

    async def promote(self, name: str, version: int) -> PromptTemplate | None:
        versions = self._prompts.get(name, [])
        target: PromptTemplate | None = None
        for p in versions:
            if p.version == version:
                p.status = "active"
                target = p
            elif p.status == "active":
                p.status = "archived"

        if self._db is not None:
            await self._db.execute("UPDATE prompts SET status = 'archived' WHERE name = $1 AND status = 'active'", name)
            await self._db.execute(
                "UPDATE prompts SET status = 'active' WHERE name = $1 AND version = $2",
                name,
                version,
            )

        if target is not None:
            self._active_cache[name] = (target, time.monotonic() + self._ttl_sec)

        if self._redis is not None:
            try:
                await self._redis.publish("tomato:prompts:invalidate", name)
            except Exception:
                pass
        return target

    async def get_active(self, name: str) -> PromptTemplate | None:
        cached = self._active_cache.get(name)
        if cached is not None and time.monotonic() < cached[1]:
            return cached[0]

        if self._db is not None:
            row = await self._db.fetchrow(
                "SELECT id::text, name, version, template, status FROM prompts WHERE name = $1 AND status = 'active' LIMIT 1",
                name,
            )
            if row is not None:
                pt = PromptTemplate(
                    id=row["id"],
                    name=row["name"],
                    version=row["version"],
                    template=row["template"],
                    status=row["status"],
                )
                self._active_cache[name] = (pt, time.monotonic() + self._ttl_sec)
                return pt

        for p in reversed(self._prompts.get(name, [])):
            if p.status == "active":
                self._active_cache[name] = (p, time.monotonic() + self._ttl_sec)
                return p
        return None

    def list_all(self) -> list[PromptTemplate]:
        out: list[PromptTemplate] = []
        for items in self._prompts.values():
            out.extend(items)
        return out
