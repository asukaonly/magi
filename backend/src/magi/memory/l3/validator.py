"""Validation and routing rules for L3 reflection candidates."""

from __future__ import annotations

from typing import Any, Iterable

from .models import L3Candidate, TaskOutcomePacket, ValidationDecision


def validate_candidate(
    candidate: L3Candidate,
    *,
    evidence_events: Iterable[dict[str, Any]],
    task_outcome: TaskOutcomePacket | None = None,
) -> ValidationDecision:
    """Return the minimal routing decision for an L3 candidate."""

    if not candidate.source_event_ids:
        return ValidationDecision(action="reject", reason="missing_evidence")

    evidence = list(evidence_events)
    if not evidence:
        return ValidationDecision(action="reject", reason="missing_evidence")

    if all(str(event.get("retention_class", "")) == "disposable" for event in evidence):
        return ValidationDecision(action="reject", reason="disposable_only")

    if candidate.summary_category == "task_reflection" or task_outcome is not None:
        if (
            candidate.summary_category != "task_reflection"
            or task_outcome is None
            or task_outcome.task_kind != "user_goal_task"
        ):
            return ValidationDecision(action="reject", reason="missing_user_task")
        cited = set(candidate.source_event_ids)
        if not cited.issubset(task_outcome.evidence_event_ids):
            return ValidationDecision(action="reject", reason="unlinked_task_evidence")
        sources = {row["event_id"]: row for row in evidence if row.get("event_id") in cited}
        if cited != sources.keys() or any(
            row.get("user_id") != task_outcome.user_id for row in sources.values()
        ):
            return ValidationDecision(action="reject", reason="missing_task_evidence")
        if not any(
            row.get("memory_domain") in {"user_authored", "external_activity", "interaction"}
            and row.get("retention_class") in {"compressible", "permanent"}
            for row in sources.values()
        ):
            return ValidationDecision(action="reject", reason="execution_only")

    return ValidationDecision(action="accept", reason="accepted")
