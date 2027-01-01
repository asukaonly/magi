"""Ground chat-only instructions without treating event text as a command."""

from __future__ import annotations

from typing import Any

from ...events.first_context import first_context_from_metadata
from .batch_models import L2EventWindow
from .claim_text import grounded_reference_surface
from .phase1_models import (
    ChatInstruction,
    L2AssertionMode,
    L2ClaimEvidenceMode,
    L2Phase1FactClaim,
    L2Phase1Result,
    L2TemporalCue,
)

_COMMUNICATION_PREFERENCES = frozenset({"PREFERRED_FORM_OF_ADDRESS", "PREFERRED_COMMUNICATION_STYLE"})
_DIRECTIVES = frozenset({"set", "change", "correct", "stop", "remember", "suggest"})


def directive_supports_claim(
    claim: L2Phase1FactClaim, review: dict[str, Any], result: L2Phase1Result,
) -> bool:
    """Check the reviewed speech act against the proposition and its own source."""
    action = review.get("chat_action")
    if action == "temporary":
        return False
    if action in ("set", "suggest") and claim.predicate not in _COMMUNICATION_PREFERENCES:
        return False
    if action == "stop" and claim.predicate != "DISALLOWED_FORM_OF_ADDRESS":
        return False
    if not isinstance(action, str) or action not in _DIRECTIVES:
        return True
    if claim.evidence_mode is not L2ClaimEvidenceMode.DIRECT:
        return True
    return grounded_reference_surface(claim, result, role="object") is not None


def reviewed_chat_instruction(
    claim: L2Phase1FactClaim, review: dict[str, Any], window: L2EventWindow,
) -> ChatInstruction | None:
    """Bind a supported, present-tense directive to the user's own evidence."""
    if (
        claim.evidence_span is None
        or claim.assertion_mode is not L2AssertionMode.ASSERTED
        or claim.evidence_mode is not L2ClaimEvidenceMode.DIRECT
        or claim.polarity != "positive"
        or claim.temporal_cue in {L2TemporalCue.ONE_OFF, L2TemporalCue.RECENT}
    ):
        return None
    matches = [
        event
        for event in window.events
        if event.author_type == "user" and event.source == "chat"
        and claim.evidence_span.locate(event, claim.evidence_text) is not None
    ]
    if len(matches) != 1:
        return None
    event = matches[0]
    predicate = claim.predicate.upper()
    context = first_context_from_metadata(event.metadata_json)
    if (
        predicate == "PREFERRED_FORM_OF_ADDRESS"
        and context
        and context["question_id"] == "preferred_name"
    ):
        return ChatInstruction("suggest", event.event_id, event.timestamp)
    action = review.get("chat_action")
    if predicate in {"REAL_NAME", "BIRTH_DATE", "BIRTH_YEAR", "STATED_AGE"}:
        return ChatInstruction("suggest", event.event_id, event.timestamp)
    if not isinstance(action, str) or action not in _DIRECTIVES:
        return None
    if review.get("directive_ref") != claim.evidence_span.ref or "directive_quote" in review:
        return None
    instruction = ChatInstruction(action, event.event_id, event.timestamp)
    if predicate == "DISALLOWED_FORM_OF_ADDRESS":
        return instruction if action == "stop" else None
    if predicate in _COMMUNICATION_PREFERENCES and action != "suggest":
        return instruction if instruction.sets_communication_preference else None
    return instruction
