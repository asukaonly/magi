"""Deterministic evidence grounding for Phase 1 fact claims."""

from __future__ import annotations

import unicodedata

from ...chat_learning import chat_learning_scope
from ..entities.identity import resolve_subject_ref, user_entity_id
from ..models import (
    L2BatchEvent,
    L2ClaimEvidenceMode,
    L2EventWindow,
    L2Phase1FactClaim,
    L2Phase1Result,
)
from ..phase1_models import L2AssertionMode, L2FactKind, L2TemporalCue
from ..claim_spans import ClaimSpanIndex
from ..claim_text import claim_object_is_literal
from ..literal_grounding import MAX_LITERAL_LENGTH, grounded_literal_surface
from ..ontology import PROFILE_SIGNAL_PREDICATES
from ..ontology_aliases import canonicalize_predicate
from .claim_evidence import selected_claim_evidence

_CONTEXTUAL_CLAIM_CONFIDENCE_CAP = 0.75
_STYLE = "PREFERRED_COMMUNICATION_STYLE"


def ground_phase1_fact_claims(
    phase1_result: L2Phase1Result,
    event_window: L2EventWindow,
    *,
    context_messages: list[dict[str, object]] | None = None,
) -> dict[str, int]:
    """Keep only claims grounded in exact current-window evidence."""
    feedback_ids = {
        event.event_id for event in event_window.events if chat_learning_scope(event.metadata_json)
    }
    if feedback_ids:
        # A feedback window is scheduled independently. Its only allowable
        # output is a reviewed literal communication choice.
        phase1_result.remember_event_ids = tuple(
            key for key in phase1_result.remember_event_ids if key not in feedback_ids
        )
        phase1_result.person_alias_declarations = [
            item for item in phase1_result.person_alias_declarations if item.event_id not in feedback_ids
        ]
        if all(event.event_id in feedback_ids or event.author_type == "assistant" for event in event_window.events):
            phase1_result.entities.clear()
    context_frame = _normalized_context_frame(context_messages)
    grounded_claims: list[L2Phase1FactClaim] = []
    rejected_count = 0

    for claim_index, claim in enumerate(phase1_result.fact_claims, start=1):
        if claim.raw_time_expression not in claim.evidence_text:
            claim.raw_time_expression = ""
        if not claim.raw_time_expression:
            claim.calendar_expression = None
        selected = selected_claim_evidence(claim, event_window)
        if not selected:
            rejected_count += 1
            continue
        event, _ = selected
        choice = _reviewed_communication_choice(claim, event)
        if event.event_id in feedback_ids and (chat_learning_scope(event.metadata_json) != "user" or not choice):
            rejected_count += 1
            continue
        if _claim_rejection_reason(claim, event, context_frame):
            rejected_count += 1
            continue
        if choice:
            if claim.predicate.upper() == _STYLE and claim.object_ref != _style_instruction(claim):
                rejected_count += 1
                continue
            # The reviewed directive establishes a fact about the user's choice.
            if claim.fact_kind is L2FactKind.STABLE_PREFERENCE:
                claim.fact_kind = L2FactKind.EXPLICIT_FACT
        claim.claim_id = f"claim:{claim_index}"
        grounded_claims.append(claim)

    phase1_result.fact_claims = grounded_claims
    return {
        "kept": len(grounded_claims),
        "rejected": rejected_count,
    }


def _style_instruction(claim: L2Phase1FactClaim) -> str | None:
    """Keep conditions, exceptions and negations in the literal sent for review."""
    instruction = claim.evidence_text.rstrip("。.!！;；").rstrip()
    # Profile normalization must never cut off a condition at the storage limit.
    if len(unicodedata.normalize("NFKC", instruction)) > MAX_LITERAL_LENGTH:
        return None
    return instruction or None


def _reviewed_communication_choice(claim: L2Phase1FactClaim, event: L2BatchEvent) -> bool:
    """Require a standing instruction bound to this claim and this chat event."""
    instruction = claim.chat_instruction
    if not instruction or instruction.event_id != event.event_id:
        return False
    if claim.predicate.upper() == "DISALLOWED_FORM_OF_ADDRESS":
        return instruction.action == "stop"
    return claim.predicate.upper() in {_STYLE, "PREFERRED_FORM_OF_ADDRESS"} and instruction.sets_communication_preference


def normalize_phase1_claim_contract(
    payload: dict[str, object],
    event_window: L2EventWindow,
    *,
    context_messages: list[dict[str, object]] | None = None,
    claim_spans: ClaimSpanIndex,
) -> list[str]:
    """Normalize safe metadata and drop invalid claims without failing the batch."""
    normalizations: list[str] = []
    raw_claims = payload.get("fact_claims")
    if not isinstance(raw_claims, list):
        return normalizations

    context_frame = _normalized_context_frame(context_messages)
    kept_claims: list[dict[str, object]] = []
    rejected_count = 0
    for index, claim in enumerate(raw_claims):
        if not isinstance(claim, dict):
            rejected_count += 1
            normalizations.append(f"fact_claims[{index}]: dropped non-object candidate")
            continue
        candidate = dict(claim)
        if not claim_spans.bind(candidate):
            rejected_count += 1
            normalizations.append(f"fact_claims[{index}]: dropped candidate (invalid evidence reference)")
            continue
        raw_cue = candidate.get("temporal_cue")
        if not isinstance(raw_cue, str) or raw_cue not in {cue.value for cue in L2TemporalCue}:
            rejected_count += 1
            normalizations.append(f"fact_claims[{index}]: dropped candidate (invalid or missing temporal_cue)")
            continue
        candidate["evidence_mode"] = (
            str(candidate.get("evidence_mode") or L2ClaimEvidenceMode.DIRECT.value)
            .strip()
            .casefold()
        )
        if not isinstance(candidate.get("antecedent_event_ids"), list):
            candidate["antecedent_event_ids"] = []
        try:
            typed_claim = L2Phase1FactClaim.from_dict(candidate)
        except (TypeError, ValueError):
            rejected_count += 1
            normalizations.append(f"fact_claims[{index}]: dropped malformed candidate")
            continue
        missing_semantic_field = _missing_semantic_field(typed_claim)
        if missing_semantic_field is not None:
            rejected_count += 1
            normalizations.append(
                f"fact_claims[{index}]: dropped candidate " f"(missing {missing_semantic_field})"
            )
            continue
        selected = selected_claim_evidence(typed_claim, event_window)
        rejection_reason = (
            _claim_rejection_reason(typed_claim, selected[0], context_frame)
            if selected else "missing exact current evidence"
        )
        if (
            not rejection_reason and selected
            and typed_claim.predicate.upper() == _STYLE
            and typed_claim.evidence_mode is L2ClaimEvidenceMode.DIRECT
            and typed_claim.subject_type == "user"
            and selected[0].source == "chat" and selected[0].author_type == "user"
        ):
            # Check the original extraction first. Never repair an invented
            # value or expand a candidate after the reviewer has approved it.
            value = _style_instruction(typed_claim)
            if value is None:
                rejection_reason = "style instruction cannot be retained whole"
            else:
                candidate["object_ref"] = value
        if rejection_reason:
            rejected_count += 1
            normalizations.append(f"fact_claims[{index}]: dropped candidate ({rejection_reason})")
            continue
        if typed_claim.evidence_mode is not L2ClaimEvidenceMode.DIRECT:
            candidate["confidence"] = min(
                float(typed_claim.confidence),
                _CONTEXTUAL_CLAIM_CONFIDENCE_CAP,
            )
        kept_claims.append(candidate)

    payload["fact_claims"] = kept_claims
    normalizations.extend(normalize_phase1_claim_raw_time_expressions(payload))
    diagnostics = payload.get("diagnostics")
    if not isinstance(diagnostics, dict):
        diagnostics = {}
        payload["diagnostics"] = diagnostics
    diagnostics["rejected_fact_claim_count"] = rejected_count
    return normalizations


def _missing_semantic_field(claim: L2Phase1FactClaim) -> str | None:
    required = {
        "subject_ref": claim.subject_ref,
        "predicate": claim.predicate,
        "object_ref": claim.object_ref,
        "object_type": claim.object_type,
        "fact_kind": getattr(claim.fact_kind, "value", claim.fact_kind),
        "polarity": claim.polarity,
        "specificity": claim.specificity,
    }
    return next(
        (field_name for field_name, value in required.items() if not str(value or "").strip()),
        None,
    )


def normalize_phase1_claim_raw_time_expressions(
    payload: dict[str, object],
) -> list[str]:
    """Keep only raw time expressions copied exactly from Claim evidence."""

    raw_claims = payload.get("fact_claims")
    if not isinstance(raw_claims, list):
        return []
    normalizations: list[str] = []
    for index, claim in enumerate(raw_claims):
        if not isinstance(claim, dict):
            continue
        raw = claim.get("raw_time_expression")
        expression = raw if isinstance(raw, str) else ""
        evidence = claim.get("evidence_text")
        evidence_text = evidence if isinstance(evidence, str) else ""
        if expression and expression in evidence_text:
            continue
        claim["raw_time_expression"] = ""
        claim["calendar_expression"] = None
        if expression:
            normalizations.append(
                f"fact_claims[{index}].raw_time_expression: rejected non-evidence substring"
            )
    return normalizations


def _claim_rejection_reason(
    claim: L2Phase1FactClaim, event: L2BatchEvent, context_frame: list[dict[str, object]],
) -> str | None:
    assertion_mode = L2AssertionMode(claim.assertion_mode)
    if assertion_mode is not L2AssertionMode.ASSERTED:
        return f"non_asserted_proposition:{assertion_mode.value}"
    by_user = event.author_type.strip().casefold() == "user"
    if not by_user and (
        claim.subject_type.casefold() == "user"
        or canonicalize_predicate(claim.predicate) in PROFILE_SIGNAL_PREDICATES
    ):
        return "user subject or profile signal lacks authored evidence"
    # A transient self reference cannot name a different user. Persistence
    # requires a concrete owner before resolving this request-local token.
    if not resolve_subject_ref(claim.subject_ref, claim.subject_type, user_entity_id(event.user_id) or "user:self"):
        return "invalid subject for evidence owner"
    mode = L2ClaimEvidenceMode.from_value(claim.evidence_mode)
    antecedent_ids = claim.antecedent_event_ids
    if mode is L2ClaimEvidenceMode.DIRECT:
        if antecedent_ids:
            return "direct claim cites context"
        return _literal_claim_rejection_reason(claim, context_frame)

    if not by_user:
        return "contextual claim lacks current user authority"

    if mode is L2ClaimEvidenceMode.CONFIRMATION:
        required_ids = _required_confirmation_antecedent_ids(context_frame)
        if not required_ids or antecedent_ids != required_ids:
            return "confirmation does not cite the immediate assistant message"
    else:
        required_ids = _required_clarification_antecedent_ids(context_frame)
        if not required_ids or antecedent_ids != required_ids:
            return "clarification does not cite the immediate context frame"

    claim.confidence = min(claim.confidence, _CONTEXTUAL_CLAIM_CONFIDENCE_CAP)
    return _literal_claim_rejection_reason(claim, context_frame)


def _literal_claim_rejection_reason(
    claim: L2Phase1FactClaim,
    context_frame: list[dict[str, object]],
) -> str | None:
    if not claim_object_is_literal(claim.predicate):
        return None
    sources = [claim.evidence_text]
    if claim.evidence_mode is not L2ClaimEvidenceMode.DIRECT:
        antecedent_ids = set(claim.antecedent_event_ids)
        sources.extend(
            str(message["content"])
            for message in context_frame
            if message["event_id"] in antecedent_ids
        )
    if grounded_literal_surface(claim.predicate, claim.object_ref, sources) is None:
        return "literal value lacks authorized evidence"
    return None


def _normalized_context_frame(
    context_messages: list[dict[str, object]] | None,
) -> list[dict[str, object]]:
    frame: list[dict[str, object]] = []
    for message in context_messages or []:
        event_id = str(message.get("event_id") or "").strip()
        content = str(message.get("content") or "").strip()
        role = str(message.get("role") or message.get("author_type") or "").strip().casefold()
        if not event_id or not content or role not in {"assistant", "user"}:
            continue
        frame.append(
            {
                "event_id": event_id,
                "role": role,
                "content": content,
                "session_seq": message.get("session_seq"),
                "timestamp": message.get("timestamp"),
            }
        )
    return frame[-3:]


def _required_confirmation_antecedent_ids(
    context_frame: list[dict[str, object]],
) -> list[str]:
    if not context_frame or context_frame[-1]["role"] != "assistant":
        return []
    return [str(context_frame[-1]["event_id"])]


def _required_clarification_antecedent_ids(
    context_frame: list[dict[str, object]],
) -> list[str]:
    if not context_frame:
        return []
    last_message = context_frame[-1]
    if last_message["role"] == "user":
        return [str(last_message["event_id"])]
    if last_message["role"] != "assistant":
        return []
    prior_user = next(
        (message for message in reversed(context_frame[:-1]) if message["role"] == "user"),
        None,
    )
    if prior_user is None:
        return []
    return [str(prior_user["event_id"]), str(last_message["event_id"])]


__all__ = [
    "ground_phase1_fact_claims",
    "normalize_phase1_claim_contract",
    "normalize_phase1_claim_raw_time_expressions",
]
