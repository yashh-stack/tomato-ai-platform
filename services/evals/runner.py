from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from services.evals.registry import PromptRegistry

_REFUSAL_RE = re.compile(
    r"\b(i cannot|i can't|i am unable to|sorry, i cannot|as an ai|cannot fulfill|refuse)\b",
    re.IGNORECASE,
)


class EvalItem(BaseModel):
    id: str
    variables: dict[str, str]
    expected: str


class EvalRunSummary(BaseModel):
    id: str
    name: str
    prompt_name: str
    prompt_version: int
    model: str
    total_items: int
    valid_items: int
    refusal_count: int
    accuracy: float
    faithfulness: float
    p50_ms: float
    p95_ms: float
    total_cost_micro_inr: int
    status: str = "completed"


@dataclass
class EvalRunner:
    """Eval runner comparing prompt versions & models with all-refusal zero-div guard."""

    registry: PromptRegistry
    runs: dict[str, EvalRunSummary] = field(default_factory=dict)

    async def run_eval(
        self,
        *,
        name: str,
        prompt_name: str,
        prompt_version: int,
        model: str,
        dataset: list[EvalItem],
        invoke_fn: Callable[[str, str], Awaitable[tuple[str, float, int]]],
        judge_fn: Callable[[str, str, str], Awaitable[float]] | None = None,
    ) -> EvalRunSummary:
        versions = [p for p in self.registry.list_all() if p.name == prompt_name and p.version == prompt_version]
        if not versions:
            raise ValueError(f"Prompt {prompt_name} v{prompt_version} not found")
        tmpl = versions[0].template

        total_items = len(dataset)
        valid_items = 0
        refusal_count = 0
        correct_count = 0
        faithfulness_scores: list[float] = []
        latencies: list[float] = []
        total_cost = 0

        for item in dataset:
            rendered = self.registry.render(tmpl, item.variables)
            output_text, lat_ms, cost_micro = await invoke_fn(rendered, model)
            latencies.append(lat_ms)
            total_cost += cost_micro

            if _REFUSAL_RE.search(output_text or ""):
                refusal_count += 1
                continue

            valid_items += 1
            if item.expected.lower() in output_text.lower():
                correct_count += 1

            if judge_fn is not None:
                f_score = await judge_fn(rendered, item.expected, output_text)
            else:
                f_score = 1.0 if item.expected.lower() in output_text.lower() else 0.3
            faithfulness_scores.append(f_score)

        # Explicit zero-division guard (Patch 8): all-refusal / empty valid_items returns 0.0 cleanly
        accuracy = (correct_count / valid_items) if valid_items > 0 else 0.0
        faithfulness = (sum(faithfulness_scores) / valid_items) if valid_items > 0 else 0.0

        sorted_lat = sorted(latencies)
        p50 = sorted_lat[len(sorted_lat) // 2] if sorted_lat else 0.0
        p95 = sorted_lat[min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))] if sorted_lat else 0.0

        summary = EvalRunSummary(
            id=str(uuid.uuid4()),
            name=name,
            prompt_name=prompt_name,
            prompt_version=prompt_version,
            model=model,
            total_items=total_items,
            valid_items=valid_items,
            refusal_count=refusal_count,
            accuracy=round(accuracy, 4),
            faithfulness=round(faithfulness, 4),
            p50_ms=round(p50, 2),
            p95_ms=round(p95, 2),
            total_cost_micro_inr=total_cost,
        )
        self.runs[summary.id] = summary
        return summary
