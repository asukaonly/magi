"""Size the enriched retrieval payload, including evidence attached after ranking."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from magi.llm.window_budget import ContextWindowBudget, estimate_context_tokens
from magi.memory.answering.window import newest_timeline_first

from .models import RetrievalPayload

# Facts are already reranked. Preserve these anchors before adding their expanded context.
_PRIORITY = (
    "l1_events",
    "l2_relationships",
    "l2_assertions",
    "l2_entity_cards",
    "l2_experiences",
    "l2_state_facts",
    "l2_state_history",
    "l2_episodes",
    "structured_results",
    "l0_workbench",
    "l3_reflections",
    "l4_procedures",
    "l1_timeline_summary",
    "l1_evidence_bundles",
)


def fit_fusion_window(
    payload: RetrievalPayload, question: str, budget: ContextWindowBudget
) -> None:
    """Keep complete ranked records inside the answering model's estimated input limit."""
    sections = {
        field.name: getattr(payload, field.name)
        for field in fields(payload)
        if field.name != "trace"
    }
    envelope: dict[str, Any] = {"question": question, "evidence": sections}
    before = estimate_context_tokens(envelope)
    if before <= budget.input_capacity:
        return
    kept: dict[str, list[dict[str, Any]]] = {name: [] for name in sections}
    envelope["evidence"] = kept
    used = estimate_context_tokens(envelope)
    for name in _PRIORITY:
        latest_first = name == "l1_timeline_summary" and newest_timeline_first(question)
        ordered = reversed(sections[name]) if latest_first else sections[name]
        for item in ordered:
            # JSON serializes each additional record as its object plus a comma and space.
            cost = estimate_context_tokens(item) + 1
            if used + cost <= budget.input_capacity:
                kept[name].append(item)
                used += cost
        if latest_first:
            kept[name].reverse()
        setattr(payload, name, kept[name])
    payload.trace["fusion_window"] = {
        "context_window": budget.context_window,
        "input_capacity": budget.input_capacity,
        "estimated_before": before,
        "estimated_after": estimate_context_tokens(envelope),
        "dropped": {
            name: len(items) - len(kept[name])
            for name, items in sections.items()
            if len(items) > len(kept[name])
        },
    }
