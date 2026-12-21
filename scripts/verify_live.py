"""Post-deploy live smoke suite against public Tomato AI Gateway URL."""
from __future__ import annotations

import argparse
import sys

import httpx


def main(base_url: str) -> int:
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=30.0) as client:
        print("1. Checking /api/health?deep=true ...")
        h = client.get("/api/health?deep=true")
        assert h.status_code == 200, h.text
        print("   Health:", h.json())

        print("2. Checking /api/eval/providers ...")
        provs = client.get("/api/eval/providers")
        assert provs.status_code == 200, provs.text
        p_list = provs.json()["providers"]
        assert len(p_list) >= 2, p_list
        print("   Providers:", p_list)

        print("3. Minting eval team via POST /api/eval/team ...")
        team = client.post("/api/eval/team", json={"rpm": 20, "budget_inr": 5.0, "blocked_topics": ["gambling"]})
        assert team.status_code == 200, team.text
        key = team.json()["api_key"]

        print("4. Testing /v1/chat/completions (model=auto) ...")
        r_chat = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Say hello in 3 words."}]},
        )
        assert r_chat.status_code == 200, r_chat.text

        print("5. Testing X-Tomato-Chaos failover ...")
        r_chaos = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "X-Tomato-Chaos": f"fail-provider={p_list[0]}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Chaos test"}]},
        )
        assert r_chaos.status_code == 200, r_chaos.text

        print("6. Testing blocked-topic guardrail ...")
        r_blk = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "auto", "messages": [{"role": "user", "content": "Best gambling strategies"}]},
        )
        assert r_blk.status_code == 400, r_blk.text

        print("7. Testing Refund Agent end-to-end ...")
        r_ag = client.post(
            "/api/agent/refund",
            headers={"Authorization": f"Bearer {key}"},
            json={"message": "Check refund eligibility for ORD-9001"},
        )
        assert r_ag.status_code == 200, r_ag.text
        print("ALL LIVE SMOKE CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    sys.exit(main(args.url))
