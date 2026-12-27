"""Accepted post-turn records and normalization at admission."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, replace
from typing import Any


@dataclass(frozen=True, slots=True)
class AcceptedConversationOutcome:
    """One durable conversation outcome admitted to shared understanding."""

    outcome_id: str
    source_turn_id: str
    user_id: str
    session_id: str
    user_message: str
    assistant_response: str
    epoch: int
    accepted_at: float
    persona_id: str | None = None
    incoming_fact_kind: str | None = None
    execution_mode: str | None = None
    task_id: str | None = None
    task_attempt: int | None = None
    delivery_attempt_no: int | None = None
    source_message_ids: tuple[str, ...] = ()
    apply_personality: bool = True
    immediate: bool = False
    batch_id: str | None = None
    relationship_feedback: bool = False


@dataclass(frozen=True, slots=True)
class AcceptedBackgroundCompletion:
    """One durable terminal background-task message eligible for L0 closure."""

    outcome_id: str
    source_turn_id: str | None
    user_id: str
    session_id: str
    task_id: str
    task_status: str
    response_text: str
    accepted_at: float
    task_attempt: int = 0


@dataclass(frozen=True, slots=True)
class AcceptedBackgroundAttempt:
    """One durably started background-task attempt eligible to reopen L0."""

    outcome_id: str
    source_turn_id: str | None
    user_id: str
    session_id: str
    task_id: str
    task_attempt: int
    accepted_at: float


@dataclass(frozen=True, slots=True)
class InteractionRequest:
    outcome_id: str
    user_id: str
    user_message: str
    response_text: str
    incoming_fact_kind: str | None
    execution_mode: str | None
    session_id: str
    source_turn_id: str
    persona_id: str | None
    source_message_ids: tuple[str, ...] = ()
    accepted_at: float | None = None
    relationship_feedback: bool = False


def normalize_outcome(
    outcome: AcceptedConversationOutcome,
) -> AcceptedConversationOutcome | None:
    outcome_id = str(outcome.outcome_id or "").strip()
    source_turn_id = str(outcome.source_turn_id or "").strip()
    session_id = str(outcome.session_id or "").strip()
    if not outcome_id or not source_turn_id or not session_id:
        return None
    accepted_at = finite_positive_timestamp(outcome.accepted_at) or time.time()
    task_id = str(outcome.task_id or "").strip() or None
    task_attempt = nonnegative_int(outcome.task_attempt)
    if task_id is not None and task_attempt is None:
        task_attempt = 0
    return replace(
        outcome,
        outcome_id=outcome_id,
        source_turn_id=source_turn_id,
        user_id=str(outcome.user_id or "").strip(),
        session_id=session_id,
        accepted_at=accepted_at,
        task_id=task_id,
        task_attempt=task_attempt,
        delivery_attempt_no=nonnegative_int(outcome.delivery_attempt_no),
        source_message_ids=tuple(
            dict.fromkeys(
                normalized
                for value in outcome.source_message_ids
                if (normalized := str(value or "").strip())
            )
        ),
    )


def normalize_completion(
    completion: AcceptedBackgroundCompletion,
) -> AcceptedBackgroundCompletion | None:
    outcome_id = str(completion.outcome_id or "").strip()
    session_id = str(completion.session_id or "").strip()
    task_id = str(completion.task_id or "").strip()
    task_status = str(completion.task_status or "").strip().lower()
    if (
        not outcome_id
        or not session_id
        or not task_id
        or task_status not in {"succeeded", "partial", "failed", "cancelled"}
    ):
        return None
    task_attempt = nonnegative_int(completion.task_attempt)
    return replace(
        completion,
        outcome_id=outcome_id,
        source_turn_id=(
            str(completion.source_turn_id or "").strip() or None
        ),
        user_id=str(completion.user_id or "").strip(),
        session_id=session_id,
        task_id=task_id,
        task_status=task_status,
        accepted_at=(
            finite_positive_timestamp(completion.accepted_at) or time.time()
        ),
        task_attempt=task_attempt if task_attempt is not None else 0,
    )


def normalize_background_attempt(
    attempt: AcceptedBackgroundAttempt,
) -> AcceptedBackgroundAttempt | None:
    outcome_id = str(attempt.outcome_id or "").strip()
    session_id = str(attempt.session_id or "").strip()
    task_id = str(attempt.task_id or "").strip()
    task_attempt = nonnegative_int(attempt.task_attempt)
    if (
        not outcome_id
        or not session_id
        or not task_id
        or task_attempt is None
    ):
        return None
    return replace(
        attempt,
        outcome_id=outcome_id,
        source_turn_id=(
            str(attempt.source_turn_id or "").strip() or None
        ),
        user_id=str(attempt.user_id or "").strip(),
        session_id=session_id,
        task_id=task_id,
        task_attempt=task_attempt,
        accepted_at=(
            finite_positive_timestamp(attempt.accepted_at) or time.time()
        ),
    )


def finite_positive_timestamp(value: Any) -> float | None:
    try:
        timestamp = float(value)
    except (TypeError, ValueError):
        return None
    if timestamp <= 0 or not math.isfinite(timestamp):
        return None
    return timestamp


def nonnegative_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None
