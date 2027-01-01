"""Rule-based memory evidence policy resolution."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from .models import (
    EvidenceClass,
    EvidenceClassification,
    GraphScope,
    L1RetrievalScope,
    PolicyDecision,
)


FACT_CANDIDATE_SCOPES = (L1RetrievalScope.FACT_AUTHORITATIVE.label, L1RetrievalScope.REVIEW_REQUIRED.label)
DIALOGUE_SCOPES = (*FACT_CANDIDATE_SCOPES, L1RetrievalScope.CONVERSATION_ONLY.label)


def is_profile_audit_source(source: object) -> bool:
    """Profile patches prove a versioned assertion, never a standalone recollection."""
    return source == "settings_profile"


def event_allows_l2_projection(event) -> bool:
    """Return whether the shared evidence policy permits an L2 write."""
    from .classifier import classify_event_evidence

    classification = classify_event_evidence(event)
    return policy_allows_l2_projection(resolve_l2_policy(classification)) or allows_candidate_claim_extraction(classification)


def policy_allows_l2_projection(policy: PolicyDecision) -> bool:
    """Return whether a resolved policy requires durable L2 projection."""
    return bool(policy.allow_graph_write or policy.allow_assertion_write)


def allows_candidate_claim_extraction(classification: EvidenceClassification) -> bool:
    """Admit user prose for interpretation without granting event-level truth."""
    return bool(
        (
            classification.evidence_class == EvidenceClass.USER_UTTERANCE.label
            or (classification.evidence_class == EvidenceClass.USER_REQUEST.label
                and classification.reason_code == "user_reply_feedback_instruction")
        )
        and classification.speaker_role == "user"
        and classification.semantic_owner == "user"
    )


def resolve_l2_extraction_policy(classification: EvidenceClassification) -> PolicyDecision:
    """Allow extraction from mixed user messages while keeping write gates closed."""
    policy = resolve_l2_policy(classification)
    if allows_candidate_claim_extraction(classification):
        return replace(policy, allow_entity_extraction=True)
    return policy


def resolve_l2_policy(classification: EvidenceClassification) -> PolicyDecision:
    """Map an evidence class to a deterministic L2 write policy."""

    try:
        return _POLICY_MATRIX[EvidenceClass.from_value(classification.evidence_class)]
    except (ValueError, KeyError) as exc:
        raise ValueError(f"Unsupported evidence_class: {classification.evidence_class}") from exc


def _read_only(scope: L1RetrievalScope, reason: str) -> PolicyDecision:
    return PolicyDecision(
        allow_entity_extraction=False,
        allow_graph_write=False,
        allow_assertion_write=False,
        allow_snapshot_impact=False,
        l1_retrieval_scope=scope.label,
        graph_scope=GraphScope.NONE.label,
        evidence_weight=0.0,
        count_as_new_evidence=False,
        require_source_backlink=False,
        skip_reason=reason,
    )


_POLICY_MATRIX: dict[EvidenceClass, PolicyDecision] = {
    EvidenceClass.USER_SELF_REPORT: PolicyDecision(
        allow_entity_extraction=True,
        allow_graph_write=True,
        allow_assertion_write=True,
        allow_snapshot_impact=True,
        l1_retrieval_scope=L1RetrievalScope.FACT_AUTHORITATIVE.label,
        graph_scope=GraphScope.FULL.label,
        evidence_weight=1.0,
        count_as_new_evidence=True,
        require_source_backlink=False,
    ),
    EvidenceClass.ASSISTANT_QUOTE: PolicyDecision(
        allow_entity_extraction=True,
        allow_graph_write=False,
        allow_assertion_write=False,
        allow_snapshot_impact=False,
        l1_retrieval_scope="source_backlink_only",
        graph_scope=GraphScope.NONE.label,
        evidence_weight=0.0,
        count_as_new_evidence=False,
        require_source_backlink=True,
        skip_reason="assistant_quote",
    ),
    EvidenceClass.EXTERNAL_OBSERVATION: PolicyDecision(
        allow_entity_extraction=True,
        allow_graph_write=True,
        allow_assertion_write=False,
        allow_snapshot_impact=False,
        l1_retrieval_scope=L1RetrievalScope.FACT_AUTHORITATIVE.label,
        graph_scope=GraphScope.FULL.label,
        evidence_weight=0.7,
        count_as_new_evidence=True,
        require_source_backlink=False,
    ),
    EvidenceClass.UNKNOWN: _read_only(L1RetrievalScope.AUDIT_ONLY, "unverified_author"),
    EvidenceClass.SYSTEM_RUNTIME: _read_only(L1RetrievalScope.AUDIT_ONLY, "system_runtime"),
    EvidenceClass.USER_UTTERANCE: _read_only(L1RetrievalScope.REVIEW_REQUIRED, "claim_review_required"),
    EvidenceClass.USER_REQUEST: _read_only(L1RetrievalScope.CONVERSATION_ONLY, "user_request"),
    EvidenceClass.ASSISTANT_TOOL_GROUNDED: _read_only(L1RetrievalScope.CONVERSATION_ONLY, "assistant_tool_grounded"),
    EvidenceClass.ASSISTANT_FREEFORM: _read_only(L1RetrievalScope.CONVERSATION_ONLY, "assistant_freeform"),
    EvidenceClass.ASSISTANT_RUNTIME_DERIVATION: _read_only(
        L1RetrievalScope.CONVERSATION_ONLY, "assistant_runtime_derivation",
    ),
}


__all__ = [
    "PolicyDecision",
    "event_allows_l2_projection",
    "policy_allows_l2_projection",
    "resolve_l2_policy",
]


_L1_SCOPE_BY_CLASS = {
    kind.label: L1RetrievalScope.from_value(policy.l1_retrieval_scope)
    for kind, policy in _POLICY_MATRIX.items()
}


USER_ORIGINAL_CLASSES = frozenset({EvidenceClass.USER_UTTERANCE.label, EvidenceClass.USER_SELF_REPORT.label})


def is_user_fact_candidate(event: Mapping[str, object]) -> bool:
    """A readable owner statement is a review candidate, never an inferred claim."""
    return event.get("evidence_class") in USER_ORIGINAL_CLASSES and recall_scope(event).label in FACT_CANDIDATE_SCOPES


def recall_scope(event: Mapping[str, object]) -> L1RetrievalScope:
    """Intersect the classification policy with any stored restriction on an L1 row."""
    kind = str(event.get("evidence_class") or "")
    expected = _L1_SCOPE_BY_CLASS.get(kind, L1RetrievalScope.NONE)
    stored = event.get("l1_retrieval_scope", expected.label)
    if expected == L1RetrievalScope.AUDIT_ONLY or stored == L1RetrievalScope.AUDIT_ONLY.label:
        return L1RetrievalScope.AUDIT_ONLY
    if "evidence_status" in event and event["evidence_status"] != "classified":
        return L1RetrievalScope.NONE
    if stored == expected.label:
        return expected
    if stored == L1RetrievalScope.CONVERSATION_ONLY.label and expected.label in FACT_CANDIDATE_SCOPES:
        return L1RetrievalScope.CONVERSATION_ONLY
    return L1RetrievalScope.NONE
