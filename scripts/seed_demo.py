"""Seed demo workspace: demo team, v1/v2 prompts, policy_docs (384-dim), and mock orders."""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import orjson

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.agent.refund_agent import DEFAULT_ORDERS, DEFAULT_POLICY_DOCS
from services.gateway.auth import hash_api_key
from services.gateway.embeddings import LocalEmbedder


async def seed(database_url: str) -> None:
    conn = await asyncpg.connect(database_url)
    embedder = LocalEmbedder()
    try:
        # 1. Demo team (non-secret viewer/demo key documented in README)
        demo_key = os.environ.get("TOMATO_DEMO_API_KEY", "tmt_demo_tomato_viewer_key_2026")
        await conn.execute(
            """
            INSERT INTO teams (
                id, name, api_key_hash, key_prefix, rpm_limit, token_budget,
                budget_micro_inr, spent_micro_inr, routing_policy, blocked_topics, is_eval_team
            ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
            ON CONFLICT (api_key_hash) DO NOTHING
            """,
            str(uuid.uuid5(uuid.NAMESPACE_DNS, "tomato-demo-team")),
            "tomato-demo",
            hash_api_key(demo_key),
            demo_key[:12],
            60,
            2_000_000,
            100_000_000,
            0,
            "cheapest",
            ["gambling", "cryptocurrency"],
            False,
        )

        # 2. Prompts v1 & v2
        await conn.execute(
            """
            INSERT INTO prompts (name, version, template, status)
            VALUES
              ('refund_resolution', 1, 'Evaluate refund for {{order_id}}: {{issue}}', 'archived'),
              ('refund_resolution', 2, 'Resolve refund for {{order_id}} ({{issue}}) using policy tools and empathetic tone.', 'active')
            ON CONFLICT (name, version) DO NOTHING
            """
        )

        # 3. Orders & Issues
        for oid, o in DEFAULT_ORDERS.items():
            await conn.execute(
                """
                INSERT INTO orders (
                    order_id, customer_name, restaurant_name, items_json,
                    total_inr, promised_delivery_mins, actual_delivery_mins, status
                ) VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7, $8)
                ON CONFLICT (order_id) DO NOTHING
                """,
                oid,
                o["customer_name"],
                o["restaurant_name"],
                orjson.dumps(o["items"]).decode("utf-8"),
                o["total_inr"],
                o["promised_delivery_mins"],
                o["actual_delivery_mins"],
                o["status"],
            )
            for issue in o["issues"]:
                await conn.execute(
                    "INSERT INTO order_issues (order_id, issue_type, severity) VALUES ($1, $2, 'high')",
                    oid,
                    issue,
                )

        # 4. Policy Docs with 384-dim embeddings
        existing_docs = await conn.fetchval("SELECT COUNT(*) FROM policy_docs")
        if existing_docs == 0:
            for doc in DEFAULT_POLICY_DOCS:
                emb = embedder.embed_sync(f"{doc['title']} {doc['content']}")
                vec_lit = "[" + ",".join(f"{x:.6f}" for x in emb) + "]"
                await conn.execute(
                    """
                    INSERT INTO policy_docs (title, category, content, embedding)
                    VALUES ($1, $2, $3, $4::vector)
                    """,
                    doc["title"],
                    doc["category"],
                    doc["content"],
                    vec_lit,
                )
        print("Seed completed successfully.")
    finally:
        await conn.close()


if __name__ == "__main__":
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        print("ERROR: DATABASE_URL is not set.")
        sys.exit(1)
    asyncio.run(seed(db_url))
