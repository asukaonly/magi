"""Pure policy helpers for HybridRetrievalService."""
from __future__ import annotations

from typing import Any

from ..answer_support import is_fact_question
from .answerability import (
    extract_comparison_spans,
    extract_query_tokens,
    extract_quoted_spans,
    has_temporal_anchor,
)
from .evidence_selection import has_strong_match
from .models import IntentDecision, IntentPurpose, RetrievalPayload, RetrievalQuery


def _automatic_original_search(request: RetrievalQuery) -> bool:
    return (
        request.interactive_search
        and not request.query_mode
        and not request.archive_cursor
        and not request.for_finding_projection
        and not request.include_conversation
    )


def intent_purpose(request: RetrievalQuery) -> IntentPurpose:
    """Apply original-record constraints to both terms and questions, with separate model hints."""
    if not _automatic_original_search(request):
        return "general"
    return "original_question" if is_fact_question(request.query) else "browse_originals"


def needs_question_expansion(
    request: RetrievalQuery, decision: IntentDecision, payload: RetrievalPayload,
) -> bool:
    """Three neighbors without a clear match do not establish coverage of a question."""
    shape = decision.recall_shape
    if not (
        intent_purpose(request) == "original_question" and decision.source == "llm"
        and not decision.expanded_queries and not decision.planned_day
        and shape.operation == "search" and shape.desired_coverage == "sample"
        and shape.freshness == "retained" and shape.time_basis == "recorded"
        and payload.trace.get("resolved_query_mode") in {"episode_recall", "exact_fact"}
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

    coverage_spans = extract_quoted_spans(query)
    missing_reason = "missing_quoted_coverage"
    if not coverage_spans:
        coverage_spans = extract_comparison_spans(query)
        missing_reason = "missing_comparison_coverage"
    if not coverage_spans:
        return None

    normalized_events = [
        {
            "event_id": str(event.get("event_id") or ""),
            "content": " ".join(extract_query_tokens(str(event.get("content") or ""))),
            "raw_content": str(event.get("content") or ""),
        }
        for event in payload.l1_events
    ]
    if not normalized_events:
        return missing_reason

    span_matches = {
        span: {
            event["event_id"] or f"idx:{index}"
            for index, event in enumerate(normalized_events)
            if span in event["content"]
        }
        for span in coverage_spans
    }
    if any(not matched_event_ids for matched_event_ids in span_matches.values()):
        return missing_reason
    if missing_reason == "missing_comparison_coverage":
        anchored_span_matches = {
            span: {
                event["event_id"] or f"idx:{index}"
                for index, event in enumerate(normalized_events)
                if span in event["content"] and has_temporal_anchor(event["raw_content"])
            }
            for span in coverage_spans
        }
        if any(not matched_event_ids for matched_event_ids in anchored_span_matches.values()):
            return missing_reason
        distinct_match_count = len(
            {event_id for matched_event_ids in anchored_span_matches.values() for event_id in matched_event_ids}
        )
        if distinct_match_count < len(coverage_spans):
            return missing_reason
    return None


def comparison_backstop_queries(
    *,
    query: str,
    payload: RetrievalPayload,
    decision_source: str,
) -> list[str]:
    comparison_spans = extract_comparison_spans(query)
    if not comparison_spans:
        comparison_spans = extract_quoted_spans(query)
    if not comparison_spans:
        return []
    if count_payload_results(payload) > 0:
        backstop_reason = rule_backstop_reason(
            query=query,
            payload=payload,
            decision_source=decision_source,
        )
        if backstop_reason not in ("missing_comparison_coverage", "missing_quoted_coverage"):
            return []

    temporal_tokens = [
        token
        for token in extract_query_tokens(query)
        if token in {
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        }
    ]
    temporal_suffix = " ".join(dict.fromkeys(temporal_tokens))
    queries: list[str] = []
    for span in comparison_spans:
        candidate_query = " ".join(part for part in (span, temporal_suffix) if part).strip()
        if candidate_query and candidate_query not in queries:
            queries.append(candidate_query)
    return queries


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
