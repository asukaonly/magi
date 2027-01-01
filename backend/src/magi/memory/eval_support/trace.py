"""Trace normalization helpers for eval-support memory queries."""

from __future__ import annotations

from typing import Any

from ..statements import attribution_label
from .contracts import EvalMemoryHit, EvalMemoryQueryResult, EvalReflection


def build_eval_hit(event: dict[str, Any]) -> EvalMemoryHit:
    """Preserve the original's speaker and record clock across both evaluation paths."""
    return EvalMemoryHit(
        event_id=str(event["event_id"]),
        session_id=_normalize_optional_text(event.get("session_id")),
        turn_id=_normalize_optional_text(event.get("turn_id")),
        score=_normalize_optional_float(event.get("score", event.get("importance_score"))),
        content=str(event.get("content") or ""),
        metadata=dict(event.get("metadata") or {}),
        speaker=attribution_label(event) or _normalize_optional_text(event.get("author_type")),
        timestamp=_normalize_optional_float(event.get("timestamp")),
    )


def build_eval_query_result(payload: Any) -> EvalMemoryQueryResult:
    """Build a normalized eval query result from retrieval payload data."""
    trace = dict(getattr(payload, "trace", {}) or {})
    trace.setdefault("l1_hit_count", len(getattr(payload, "l1_events", []) or []))
    reflections = []
    for item in getattr(payload, "l3_reflections", []) or []:
        text = item.get("summary") or item.get("content")
        refs = item.get("source_event_ids")
        if (isinstance(text, str) and text.strip() and isinstance(refs, list) and refs
                and all(isinstance(ref, str) and ref.strip() for ref in refs)):
            reflections.append(EvalReflection(text.strip(), list(dict.fromkeys(refs))))
    return EvalMemoryQueryResult(
        hits=[build_eval_hit(row) for row in payload.l1_events if row.get("event_id")],
        evidence_bundles=[
            {
                "session_id": bundle.get("session_id"),
                "hit_event_ids": bundle.get("hit_event_ids", []),
                "hit_turn_ids": bundle.get("hit_turn_ids", []),
                "neighbor_expansion_applied": bool(bundle.get("neighbor_expansion_applied")),
                "events": bundle["answer_events"],
            }
            for bundle in getattr(payload, "l1_evidence_bundles", ()) if bundle.get("answer_events")
        ],
        timeline_summary=[
            dict(item) for item in (getattr(payload, "l1_timeline_summary", []) or [])
        ],
        l2_entity_cards=[dict(card) for card in (getattr(payload, "l2_entity_cards", []) or [])],
        l2_relationships=[dict(rel) for rel in (getattr(payload, "l2_relationships", []) or [])],
        l2_assertions=[dict(a) for a in (getattr(payload, "l2_assertions", []) or [])],
        l2_episodes=[dict(ep) for ep in (getattr(payload, "l2_episodes", []) or [])],
        l2_experiences=[dict(exp) for exp in (getattr(payload, "l2_experiences", []) or [])],
        l3_reflections=reflections,
        trace=trace,
    )


def _normalize_optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
