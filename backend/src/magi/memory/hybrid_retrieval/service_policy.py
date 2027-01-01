"""Pure policy helpers for HybridRetrievalService."""
from __future__ import annotations

from typing import Any

from .evidence_selection import has_strong_match
from .explicit_intent import quoted_literals
from .models import IntentDecision, IntentPurpose, RetrievalPayload, RetrievalQuery


def intent_purpose(request: RetrievalQuery) -> IntentPurpose:
    """The host identifies the search surface. The model interprets the words."""
    if (
        request.interactive_search and not request.query_mode and not request.archive_cursor
        and not request.for_finding_projection and not request.include_conversation
    ):
        return "browse_originals"
    return "general"


def needs_question_expansion(
    request: RetrievalQuery, decision: IntentDecision, payload: RetrievalPayload,
) -> bool:
    """Three neighbors without a clear match do not establish coverage of a question."""
    shape = decision.recall_shape
    if not (
        intent_purpose(request) == "browse_originals" and decision.source == "llm"
        and not decision.expanded_queries and not decision.planned_day
        and shape.operation == "search" and shape.desired_coverage == "sample"
        and shape.freshness == "retained" and shape.time_basis == "recorded"
        and decision.query_mode in {"episode_recall", "exact_fact"}
        and len(payload.l1_events) >= 3
    ):
        return False
    return not any(has_strong_match(row) for row in payload.l1_events[:3])


def plan_signature(plan: Any) -> tuple[str, str, bool]:
    content_query = getattr(getattr(plan, "conditions", None), "content_query", "") or ""
    return (str(getattr(plan, "layer", "")), str(content_query), bool(getattr(plan, "is_fallback", False)))


def count_payload_results(payload: RetrievalPayload) -> int:
    return (
        len(payload.l1_events)
        + len(payload.l2_entity_cards)
        + len(payload.l2_relationships)
        + len(payload.l2_assertions)
        + len(payload.l2_episodes)
        + len(payload.l2_experiences)
        + len(payload.l2_state_facts)
        + len(payload.l2_state_history)
        + len(payload.l3_reflections)
        + len(payload.l4_procedures)
    )


def rule_backstop_reason(
    *,
    query: str,
    payload: RetrievalPayload,
    decision_source: str,
) -> str | None:
    if decision_source != "llm":
        return None
    if count_payload_results(payload) == 0:
        return "empty_primary"

    actionable_count = (
        len(payload.l1_events)
        + len(payload.l2_relationships)
        + len(payload.l2_assertions)
        + len(payload.l2_experiences)
        + len(payload.l3_reflections)
        + len(payload.l4_procedures)
    )
    if actionable_count == 0:
        return "l2_entity_card_only"
    if not payload.l1_events:
        return "l1_empty_with_l2_data"

    return "missing_quoted_coverage" if missing_literals(query, payload) else None


def missing_literals(query: str, payload: RetrievalPayload) -> list[str]:
    """Check literal coverage only. Retrieval does not decide whether a claim is supported."""
    literals = quoted_literals(query)
    if not literals:
        return []
    contents = [str(event.get("content") or "").casefold() for event in payload.l1_events]
    return [value for value in literals if not any(value.casefold() in text for text in contents)]


def bundle_neighbor_window(_query: str) -> int:
    return 5


def hit_score(hit: dict[str, Any]) -> float:
    for key in ("reranker_score", "retrieval_score"):
        val = hit.get(key)
        if val is not None:
            return float(val)
    trace = hit.get("retrieval_trace")
    if isinstance(trace, dict):
        val = trace.get("base_rrf_score")
        if val is not None:
            return float(val)
    return 0.0
