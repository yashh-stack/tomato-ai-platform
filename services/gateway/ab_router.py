from __future__ import annotations

import hashlib
import math
import random
from typing import Any


def select_ab_variant(
    ab_config: dict[str, Any],
    session_id: str | None = None,
    *,
    team_id: str = "",
    prompt_text: str = "",
) -> dict[str, Any] | None:
    """Weighted A/B variant selector with deterministic hash bucket (team_id + session_or_prompt)."""
    variants = ab_config.get("variants") or []
    if not variants:
        return None
    total_weight = sum(max(0, int(v.get("weight", 0))) for v in variants)
    if total_weight <= 0:
        return variants[0]

    seed = f"{team_id}:{session_id or prompt_text}"
    if session_id or prompt_text:
        digest = hashlib.sha256(seed.encode("utf-8")).digest()
        bucket = int.from_bytes(digest[:4], "big") % total_weight
    else:
        bucket = random.randint(0, total_weight - 1)

    acc = 0
    for v in variants:
        acc += max(0, int(v.get("weight", 0)))
        if bucket < acc:
            return v
    return variants[-1]


def compute_ab_z_test(traces: list[dict[str, Any]], var_a: str = "A", var_b: str = "B") -> dict[str, Any]:
    """Compute per-variant latency p95, error rate, cost/req, and two-sample z-test p-value on latency."""
    groups: dict[str, list[dict[str, Any]]] = {var_a: [], var_b: []}
    for t in traces:
        v = t.get("ab_variant")
        if v in groups:
            groups[v].append(t)

    summary: dict[str, Any] = {}
    for name, items in groups.items():
        n = len(items)
        lats = sorted(float(x.get("latency_ms", 0.0)) for x in items)
        errs = sum(1 for x in items if int(x.get("status", 200)) >= 400)
        costs = [int(x.get("cost_micro_inr", 0)) for x in items]
        mean_lat = sum(lats) / n if n else 0.0
        p95 = lats[min(n - 1, int(n * 0.95))] if n else 0.0
        summary[name] = {
            "count": n,
            "mean_latency_ms": round(mean_lat, 2),
            "p95_latency_ms": round(p95, 2),
            "error_rate": round(errs / n, 4) if n else 0.0,
            "avg_cost_inr": round((sum(costs) / n) / 1_000_000, 6) if n else 0.0,
        }

    # Two-sample z-test on latency
    la = [float(x.get("latency_ms", 0.0)) for x in groups[var_a]]
    lb = [float(x.get("latency_ms", 0.0)) for x in groups[var_b]]
    z_score = 0.0
    p_value = 1.0
    if len(la) >= 2 and len(lb) >= 2:
        ma = sum(la) / len(la)
        mb = sum(lb) / len(lb)
        va = sum((x - ma) ** 2 for x in la) / (len(la) - 1)
        vb = sum((x - mb) ** 2 for x in lb) / (len(lb) - 1)
        se = math.sqrt(va / len(la) + vb / len(lb))
        if se > 0:
            z_score = (ma - mb) / se
            p_value = math.erfc(abs(z_score) / math.sqrt(2.0))

    return {
        "variants": summary,
        "z_score": round(z_score, 4),
        "p_value": round(p_value, 6),
        "significant_at_05": p_value < 0.05,
    }
