"""Size the enriched retrieval payload, including evidence attached after ranking."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from magi.llm.window_budget import ContextWindowBudget, estimate_context_tokens
from magi.memory.answering.window import ANCHOR_EXCEEDS_WINDOW, newest_timeline_first
from magi.memory.privacy_filter import parse_event_metadata, should_exclude_event_from_llm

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


def compact_anchor_metadata(anchor: dict[str, Any]) -> dict[str, Any]:
    """Keep source ownership, turn identity, privacy and the complete original text."""
    if not anchor.get("content") or not (anchor.get("metadata") or anchor.get("metadata_json")):
        return anchor
    metadata = parse_event_metadata(anchor.get("metadata") or anchor.get("metadata_json"))
    compact = {k: v for k, v in anchor.items() if k not in {"metadata", "metadata_json"}}
    compact["metadata"] = {
        name: metadata[name]
        for name in (
            "source_connection_id",
            "source_id",
            "source_object_id",
            "source_object_version",
            "source_domain",
            "source_provider",
            "source_account",
            "source_content_fields",
            "thread_id",
            "turn_id",
            "author_type",
            "speaker",
            "correction_status",
            "evidence_semantics",
            "evidence_class",
        )
        if name in metadata
    }
    if not compact.get("turn_id") and metadata.get("turn_id"):
        compact["turn_id"] = metadata["turn_id"]
    # Preserve the egress decision made with all original metadata, including URLs
    # or privacy policies that the compact representation no longer needs to render.
    if should_exclude_event_from_llm(anchor, is_local_provider=False):
        compact["exclude_from_llm"] = True
    return compact


def mark_anchor_overflow(payload: RetrievalPayload) -> None:
    payload.trace[ANCHOR_EXCEEDS_WINDOW] = True
    for field in fields(payload):
        if field.name != "trace":
            setattr(payload, field.name, [])


def fit_fusion_window(
    payload: RetrievalPayload, question: str, budget: ContextWindowBudget
) -> None:
    """Keep complete ranked records inside the answering model's estimated input limit."""
    if payload.trace.get(ANCHOR_EXCEEDS_WINDOW):
        mark_anchor_overflow(payload)
        return
    sections = {
        field.name: getattr(payload, field.name)
        for field in fields(payload)
        if field.name != "trace"
        and not (field.name == "l1_events" and "finding_input_capacity" in payload.trace)
    }
    envelope: dict[str, Any] = {"question": question, "evidence": sections}
    before = estimate_context_tokens(envelope)
    if before <= budget.input_capacity:
        return
    kept: dict[str, list[dict[str, Any]]] = {name: [] for name in sections}
    envelope["evidence"] = kept
    used = estimate_context_tokens(envelope)
    for name in _PRIORITY:
        if name not in sections:
            continue
        latest_first = name == "l1_timeline_summary" and newest_timeline_first(question)
        ordered = reversed(sections[name]) if latest_first else sections[name]
        for index, item in enumerate(ordered):
            # JSON adds a comma and space between records. The complete empty envelope
            # has already been charged, including its question and all section names.
            cost = estimate_context_tokens(item) + 1
            if name == "l1_events" and index == 0 and used + cost > budget.input_capacity:
                kept[name].append(item)
                used = estimate_context_tokens(envelope)
                if used > budget.input_capacity:
                    kept[name][0] = compact_anchor_metadata(item)
                    used = estimate_context_tokens(envelope)
                if used > budget.input_capacity:
                    mark_anchor_overflow(payload)
                    return
                continue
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
