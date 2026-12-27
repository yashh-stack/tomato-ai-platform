from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any

import orjson

from services.gateway.embeddings import LocalEmbedder, cosine_similarity

_TEMPORAL_OR_ACCOUNT_RE = re.compile(
    r"\b(today|now|yesterday|latest|current|my order|order\s*#|refund status|tracking)\b",
    re.IGNORECASE,
)


@dataclass
class CacheHit:
    tier: str  # "L1" or "L2"
    response_json: dict[str, Any]
    similarity: float = 1.0


def is_cache_eligible(
    payload: dict[str, Any],
    *,
    no_cache_header: bool,
    pii_redacted_count: int,
) -> bool:
    if no_cache_header or pii_redacted_count > 0:
        return False
    if payload.get("tools") or payload.get("tool_choice"):
        return False
    temp = payload.get("temperature")
    if temp is not None and float(temp) > 0.3:
        return False
    for msg in payload.get("messages") or []:
        c = msg.get("content")
        if isinstance(c, str) and _TEMPORAL_OR_ACCOUNT_RE.search(c):
            return False
    return True


def canonical_query_text(messages: list[dict[str, Any]]) -> str:
    return "\n".join(
        f"{m.get('role', 'user')}: {m.get('content', '')}"
        for m in messages
        if isinstance(m.get("content"), str)
    ).strip()


def compute_response_format_hash(response_format: dict[str, Any] | None) -> str:
    if not response_format:
        return ""
    return hashlib.sha256(orjson.dumps(response_format, option=orjson.OPT_SORT_KEYS)).hexdigest()[:16]


def compute_l1_key(
    *,
    team_id: str,
    model_policy: str,
    effective_model: str,
    prompt_version: int,
    max_tokens: int,
    response_format_hash: str,
    messages: list[dict[str, Any]],
) -> str:
    raw = orjson.dumps(
        {
            "team_id": team_id,
            "policy": model_policy,
            "model": effective_model,
            "pv": prompt_version,
            "max_tokens": max_tokens,
            "rf": response_format_hash,
            "messages": messages,
        },
        option=orjson.OPT_SORT_KEYS,
    )
    return "tomato:l1:" + hashlib.sha256(raw).hexdigest()


class SemanticCache:
    """Two-tier cache: L1 Redis exact hash + L2 pgvector HNSW (384-dim) with in-memory fallback."""

    def __init__(
        self,
        *,
        redis_client: Any,
        db_pool: Any,
        embedder: LocalEmbedder,
        threshold: float = 0.94,
        ttl_seconds: int = 86400,
    ) -> None:
        self._redis = redis_client
        self._db = db_pool
        self._embedder = embedder
        self.threshold = threshold
        self.ttl_seconds = ttl_seconds
        # In-memory L2 fallback for unit tests without live Postgres
        self._mem_entries: list[dict[str, Any]] = []

    async def lookup(
        self,
        *,
        team_id: str,
        model_policy: str,
        effective_model: str,
        prompt_version: int,
        max_tokens: int,
        response_format_hash: str,
        messages: list[dict[str, Any]],
    ) -> tuple[CacheHit | None, list[float] | None, float]:
        l1_key = compute_l1_key(
            team_id=team_id,
            model_policy=model_policy,
            effective_model=effective_model,
            prompt_version=prompt_version,
            max_tokens=max_tokens,
            response_format_hash=response_format_hash,
            messages=messages,
        )

        # 1. L1 Redis exact canonical lookup
        if self._redis is not None:
            try:
                raw = await self._redis.get(l1_key)
                if raw:
                    await self._redis.incr("tomato:metrics:cache_hits")
                    return CacheHit(tier="L1", response_json=orjson.loads(raw), similarity=1.0), None, 0.0
            except Exception:
                pass

        # 2. Compute local 384-dim ONNX embedding
        t_emb0 = time.perf_counter()
        q_text = canonical_query_text(messages)
        embedding = await self._embedder.embed(q_text)
        embed_ms = (time.perf_counter() - t_emb0) * 1000.0

        # 3. L2 Postgres pgvector HNSW (with hnsw.iterative_scan = 'relaxed_order')
        if self._db is not None:
            vec_literal = "[" + ",".join(f"{x:.6f}" for x in embedding) + "]"
            async with self._db.acquire() as conn, conn.transaction():
                await conn.execute("SET LOCAL hnsw.iterative_scan = 'relaxed_order'")
                row = await conn.fetchrow(
                    """
                        SELECT response_json, 1 - (embedding <=> $1::vector) AS sim
                        FROM semantic_cache
                        WHERE team_id = $2::uuid
                          AND model_policy = $3
                          AND effective_model = $4
                          AND prompt_version = $5
                          AND max_tokens = $6
                          AND response_format_hash = $7
                          AND expires_at > NOW()
                        ORDER BY embedding <=> $1::vector
                        LIMIT 1
                        """,
                    vec_literal,
                    team_id,
                    model_policy,
                    effective_model,
                    prompt_version,
                    max_tokens,
                    response_format_hash,
                )
            if row and float(row["sim"]) >= self.threshold:
                if self._redis is not None:
                    try:
                        await self._redis.incr("tomato:metrics:cache_hits")
                    except Exception:
                        pass
                resp_obj = row["response_json"]
                if isinstance(resp_obj, str):
                    resp_obj = orjson.loads(resp_obj)
                return CacheHit(tier="L2", response_json=resp_obj, similarity=float(row["sim"])), embedding, embed_ms
        else:
            now = time.time()
            best_sim = -1.0
            best_entry: dict[str, Any] | None = None
            for entry in self._mem_entries:
                if (
                    entry["team_id"] == team_id
                    and entry["model_policy"] == model_policy
                    and entry["effective_model"] == effective_model
                    and entry["prompt_version"] == prompt_version
                    and entry["max_tokens"] == max_tokens
                    and entry["response_format_hash"] == response_format_hash
                    and entry["expires_at"] > now
                ):
                    sim = cosine_similarity(embedding, entry["embedding"])
                    if sim > best_sim:
                        best_sim = sim
                        best_entry = entry
            if best_entry is not None and best_sim >= self.threshold:
                if self._redis is not None:
                    await self._redis.incr("tomato:metrics:cache_hits")
                return CacheHit(tier="L2", response_json=best_entry["response_json"], similarity=best_sim), embedding, embed_ms

        if self._redis is not None:
            try:
                await self._redis.incr("tomato:metrics:cache_misses")
            except Exception:
                pass
        return None, embedding, embed_ms

    async def store(
        self,
        *,
        team_id: str,
        model_policy: str,
        effective_model: str,
        prompt_version: int,
        max_tokens: int,
        response_format_hash: str,
        messages: list[dict[str, Any]],
        response_json: dict[str, Any],
        embedding: list[float] | None,
    ) -> None:
        l1_key = compute_l1_key(
            team_id=team_id,
            model_policy=model_policy,
            effective_model=effective_model,
            prompt_version=prompt_version,
            max_tokens=max_tokens,
            response_format_hash=response_format_hash,
            messages=messages,
        )
        if self._redis is not None:
            try:
                await self._redis.set(l1_key, orjson.dumps(response_json), ex=self.ttl_seconds)
            except Exception:
                pass

        if embedding is None:
            embedding = await self._embedder.embed(canonical_query_text(messages))

        q_text = canonical_query_text(messages)
        q_hash = hashlib.sha256(q_text.encode("utf-8")).hexdigest()

        if self._db is not None:
            vec_literal = "[" + ",".join(f"{x:.6f}" for x in embedding) + "]"
            await self._db.execute(
                """
                INSERT INTO semantic_cache (
                    team_id, model_policy, effective_model, prompt_version,
                    max_tokens, response_format_hash, query_hash, query_text,
                    response_json, embedding, ttl_seconds, expires_at
                ) VALUES (
                    $1::uuid, $2, $3, $4, $5, $6, $7, $8, $9::jsonb,
                    $10::vector, $11::int, NOW() + ($11::int * INTERVAL '1 second')
                )
                """,
                team_id,
                model_policy,
                effective_model,
                prompt_version,
                max_tokens,
                response_format_hash,
                q_hash,
                q_text,
                orjson.dumps(response_json).decode("utf-8"),
                vec_literal,
                self.ttl_seconds,
            )
        else:
            self._mem_entries.append(
                {
                    "team_id": team_id,
                    "model_policy": model_policy,
                    "effective_model": effective_model,
                    "prompt_version": prompt_version,
                    "max_tokens": max_tokens,
                    "response_format_hash": response_format_hash,
                    "response_json": response_json,
                    "embedding": embedding,
                    "expires_at": time.time() + self.ttl_seconds,
                }
            )
