"""Shared chat persistence contracts and value codecs."""

from dataclasses import dataclass
from typing import Any, Literal

PostTurnSource = Literal["conversation", "bootstrap", "first_context_story"]


@dataclass(frozen=True, slots=True)
class PostTurnReplyFeedback:
    """Feedback metadata read from the accepted user message on every lease."""

    outcome_id: str
    message_id: str
    scope: str


@dataclass(frozen=True, slots=True)
class PostTurnBatchLease:
    batch_id: str
    token: str
    outcome_ids: tuple[str, ...]
    attempt_count: int
    analysis: dict[str, Any] | None
    settled: frozenset[str]
    persona_id: str
    reply_feedback: tuple[PostTurnReplyFeedback, ...]


class PostTurnLeaseLost(RuntimeError):
    """Durable post-turn ownership ended during analysis or settlement."""
