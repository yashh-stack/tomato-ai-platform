from __future__ import annotations

import uuid
from typing import Any

import httpx
import orjson

from services.agent.rag import HybridPolicyRetriever
from services.gateway.embeddings import LocalEmbedder

DEFAULT_POLICY_DOCS = [
    {
        "id": "pol-cold-food",
        "title": "Cold Food Quality Policy",
        "category": "quality",
        "content": "Orders delivered with cold food qualify for a 50% instant refund up to 300 INR, or 100% if delayed by >20 minutes.",
    },
    {
        "id": "pol-missing-item",
        "title": "Missing Item Policy",
        "category": "missing",
        "content": "Missing items from a sealed order qualify for a 100% refund of the missing item value plus a 50 INR goodwill credit.",
    },
    {
        "id": "pol-late-delivery",
        "title": "Late Delivery Guarantee",
        "category": "delivery",
        "content": "Deliveries exceeding promised_delivery_mins by more than 15 minutes qualify for a 100 INR late-delivery refund.",
    },
]

DEFAULT_ORDERS = {
    "ORD-9001": {
        "order_id": "ORD-9001",
        "customer_name": "Aarav Mehta",
        "restaurant_name": "Spice Route Biryani",
        "items": [{"name": "Hyderabadi Dum Biryani", "price_inr": 320}],
        "total_inr": 320.0,
        "promised_delivery_mins": 30,
        "actual_delivery_mins": 58,
        "issues": ["cold_food", "late_delivery"],
        "status": "delivered",
    },
    "ORD-9002": {
        "order_id": "ORD-9002",
        "customer_name": "Priya Nair",
        "restaurant_name": "Bombay Burger Club",
        "items": [{"name": "Smash Burger", "price_inr": 250}, {"name": "Masala Fries", "price_inr": 110}],
        "total_inr": 360.0,
        "promised_delivery_mins": 25,
        "actual_delivery_mins": 24,
        "issues": ["missing_item"],
        "status": "delivered",
    },
}


class RefundAgentService:
    """Tomato Refund-Resolution Agent. Strictly calls ONLY /v1/chat/completions (zero direct SDKs)."""

    def __init__(self, embedder: LocalEmbedder) -> None:
        self.retriever = HybridPolicyRetriever(embedder=embedder)
        self.retriever.index_docs(DEFAULT_POLICY_DOCS)
        self.orders: dict[str, dict[str, Any]] = dict(DEFAULT_ORDERS)
        self.refund_ledger: list[dict[str, Any]] = []

    def get_order(self, order_id: str) -> dict[str, Any]:
        return self.orders.get(order_id, {"error": f"Order {order_id} not found"})

    def check_refund_eligibility(self, order_id: str) -> dict[str, Any]:
        order = self.orders.get(order_id)
        if not order:
            return {"eligible": False, "reason": "Order not found", "recommended_inr": 0.0}
        issues = order.get("issues", [])
        delay = order["actual_delivery_mins"] - order["promised_delivery_mins"]
        if "cold_food" in issues and delay > 20:
            return {"eligible": True, "reason": "Cold food + >20m delay (100% refund)", "recommended_inr": order["total_inr"]}
        if "cold_food" in issues:
            return {"eligible": True, "reason": "Cold food quality issue (50% refund)", "recommended_inr": min(300.0, order["total_inr"] * 0.5)}
        if "missing_item" in issues:
            return {"eligible": True, "reason": "Missing item reported", "recommended_inr": 160.0}
        if delay > 15:
            return {"eligible": True, "reason": "Late delivery >15m", "recommended_inr": 100.0}
        return {"eligible": False, "reason": "Within SLA and no issues recorded", "recommended_inr": 0.0}

    def issue_refund(self, order_id: str, amount_inr: float, reason: str, session_id: str) -> dict[str, Any]:
        entry = {
            "refund_id": str(uuid.uuid4()),
            "order_id": order_id,
            "amount_inr": round(float(amount_inr), 2),
            "reason": reason,
            "session_id": session_id,
        }
        self.refund_ledger.append(entry)
        return {"status": "issued", **entry}

    async def lookup_policy(self, query: str) -> list[dict[str, str | float]]:
        return await self.retriever.retrieve(query, top_k=2)

    async def run_turn(
        self,
        *,
        gateway_client: httpx.AsyncClient,
        api_key: str,
        user_message: str,
        session_id: str,
    ) -> dict[str, Any]:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": "get_order",
                    "description": "Fetch order details and recorded issues",
                    "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "check_refund_eligibility",
                    "description": "Check deterministic refund eligibility for an order",
                    "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "lookup_policy",
                    "description": "Hybrid RAG search over Tomato refund policies",
                    "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "issue_refund",
                    "description": "Issue an approved INR refund to the refund ledger",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "order_id": {"type": "string"},
                            "amount_inr": {"type": "number"},
                            "reason": {"type": "string"},
                        },
                        "required": ["order_id", "amount_inr", "reason"],
                    },
                },
            },
        ]

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": "You are the Tomato Refund-Resolution Agent. Use tools to verify order, policy, and eligibility before issuing a refund."},
            {"role": "user", "content": user_message},
        ]
        tool_trace: list[dict[str, Any]] = []
        trace_ids: list[str] = []

        for _ in range(8):
            resp = await gateway_client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "X-Tomato-Session-Id": session_id},
                json={"model": "auto", "messages": messages, "tools": tools, "tool_choice": "auto"},
            )
            resp.raise_for_status()
            if resp.headers.get("X-Tomato-Trace-Id"):
                trace_ids.append(resp.headers["X-Tomato-Trace-Id"])
            data = resp.json()
            msg = data["choices"][0]["message"]
            messages.append(msg)

            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return {
                    "session_id": session_id,
                    "answer": msg.get("content", ""),
                    "tool_calls": tool_trace,
                    "trace_ids": trace_ids,
                }

            for tc in tool_calls:
                fn_name = tc["function"]["name"]
                args = orjson.loads(tc["function"]["arguments"]) if isinstance(tc["function"]["arguments"], str) else tc["function"]["arguments"]
                out: Any
                if fn_name == "get_order":
                    out = self.get_order(args["order_id"])
                elif fn_name == "check_refund_eligibility":
                    out = self.check_refund_eligibility(args["order_id"])
                elif fn_name == "lookup_policy":
                    out = await self.lookup_policy(args["query"])
                elif fn_name == "issue_refund":
                    out = self.issue_refund(args["order_id"], args["amount_inr"], args["reason"], session_id)
                else:
                    out = {"error": f"Unknown tool {fn_name}"}

                tool_trace.append({"tool": fn_name, "args": args, "result": out})
                messages.append({"role": "tool", "tool_call_id": tc["id"], "name": fn_name, "content": orjson.dumps(out).decode("utf-8")})

        return {"session_id": session_id, "answer": "Max tool steps reached.", "tool_calls": tool_trace, "trace_ids": trace_ids}
