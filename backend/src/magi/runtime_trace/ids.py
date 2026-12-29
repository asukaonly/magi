"""Shared runtime trace identifier helpers."""

from __future__ import annotations

from typing import Any, Literal
from uuid import NAMESPACE_URL, uuid5


def normalize_turn_id(turn_id: object) -> str:
    return str(turn_id or "").strip()


def build_trace_id(turn_id: object) -> str:
    normalized_turn_id = normalize_turn_id(turn_id)
    return f"trace:{normalized_turn_id}" if normalized_turn_id else ""


def build_root_span_id(turn_id: object) -> str:
    normalized_turn_id = normalize_turn_id(turn_id)
    return f"{normalized_turn_id}:turn" if normalized_turn_id else ""


def turn_span_id(
    turn_id: str, kind: Literal["response_emit", "rhythm_processing", "capability_resolution"],
) -> str:
    """Name a single turn-level observation."""
    return f"{turn_id}:{kind}"


def model_span_id(context: dict[str, Any] | None) -> str | None:
    """Name one agent attempt, including retries of the same logical decision."""
    if not context:
        return None
    decision, request = context.get("decision_id"), context.get("request_id")
    if not isinstance(decision, str) or not decision or not isinstance(request, str) or not request:
        return None
    return uuid5(NAMESPACE_URL, f"magi:llm:{len(decision)}:{decision}:{request}").hex


def iteration_span_id(run_id: str, step: int) -> str:
    """A step belongs to one run even when it shares a turn with another branch."""
    return uuid5(NAMESPACE_URL, f"magi:step:{len(run_id)}:{run_id}:{step}").hex


def tool_span_id(run_id: str, step: int, call_id: str) -> str:
    """Tool call IDs belong to one step in one run."""
    return uuid5(NAMESPACE_URL, f"magi:tool:{len(run_id)}:{run_id}:{step}:{call_id}").hex


def enrich_event_context_with_turn_trace(
    event_context: dict[str, Any] | None,
    *,
    turn_id: object | None = None,
) -> dict[str, Any]:
    """Add deterministic turn trace identifiers to an LLM event context."""
    context = dict(event_context or {})
    normalized_turn_id = normalize_turn_id(
        turn_id if turn_id is not None else context.get("turn_id")
    )
    if not normalized_turn_id:
        return context
    context["turn_id"] = normalized_turn_id
    context.setdefault("trace_id", build_trace_id(normalized_turn_id))
    context.setdefault("parent_span_id", build_root_span_id(normalized_turn_id))
    return context


__all__ = [
    "normalize_turn_id",
    "build_trace_id",
    "build_root_span_id",
    "turn_span_id",
    "model_span_id",
    "iteration_span_id",
    "tool_span_id",
    "enrich_event_context_with_turn_trace",
]
