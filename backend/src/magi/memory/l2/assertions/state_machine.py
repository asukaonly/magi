"""Shared validation-state derivation for ToM assertion writes and reconcile."""

from __future__ import annotations

from magi import config

from ..profile_protection import requires_profile_confirmation

_TEMPORARY_STATE_TRAITS = frozenset({"stress_level", "mood", "engagement"})

# Validation states representing live, retrievable assertions. These are the only
# non-terminal states `derive_validation_state` emits — read paths must allow
# exactly these (plus history below), never phantom values like "active".
ACTIVE_VALIDATION_STATES: tuple[str, ...] = ("tentative", "corroborated", "stable")

# Live states plus historically-true-but-replaced facts, surfaced only for
# time-scoped ("as_of"/"during"/...) queries.
HISTORICAL_VALIDATION_STATES: tuple[str, ...] = ACTIVE_VALIDATION_STATES + ("superseded",)

# Governance statuses set by forget/reject cascades. They leave validation_state
# untouched, so read paths must exclude them by `status` regardless of
# validation_state, or forgotten data leaks back into retrieval.
RETRIEVAL_EXCLUDED_STATUSES: tuple[str, ...] = (
    "archived",
    "invalidated",
    "user_rejected",
    "shadow",
)


def compute_confidence(evidence_count: int) -> float:
    """Base confidence curve from accumulated evidence count."""
    policy = config.get_config().agent.memory.l2.assertion
    score = policy.confidence_base + policy.confidence_slope * max(0, evidence_count - 1)
    return min(policy.confidence_ceiling, score)


def derive_validation_state(
    *,
    current_state: str,
    current_confidence: float,
    evidence_count: int,
    time_span_hours: float,
    trait_name: str,
    user_feedback: str | None = None,
) -> tuple[str, float, str]:
    """Apply owner feedback, terminal states, then evidence under one configuration."""
    policy = config.get_config().agent.memory.l2.assertion
    temporary = trait_name in _TEMPORARY_STATE_TRAITS
    stable_kind = "temporary_state" if temporary else "stable_trait"
    if user_feedback == "rejected":
        return "user_rejected", policy.user_rejected_confidence, "volatile_pattern"
    if user_feedback == "confirmed":
        return "stable", max(current_confidence, policy.user_confirmed_confidence_floor), stable_kind

    ceiling = {
        "user_rejected": policy.user_rejected_confidence,
        "expired": policy.expired_confidence_ceiling,
        "contradicted": policy.contradicted_confidence_ceiling,
    }.get(current_state)
    if ceiling is not None:
        return current_state, min(current_confidence, ceiling), "volatile_pattern"

    # Repetition cannot consent to a lasting profile choice.
    needs_consent = current_state == "tentative" and requires_profile_confirmation(trait_name)
    if not needs_consent:
        if evidence_count >= policy.stable_evidence_count and time_span_hours >= policy.stable_time_span_hours:
            return "stable", max(current_confidence, policy.stable_confidence_floor), stable_kind
        if temporary and evidence_count >= 1:
            floor = policy.temporary_corroborated_confidence_floor
            return "corroborated", max(current_confidence, floor), "temporary_state"
        if evidence_count >= policy.corroborated_evidence_count:
            floor = policy.corroborated_confidence_floor
            return "corroborated", max(current_confidence, floor), "volatile_pattern"

    return "tentative", min(current_confidence, policy.tentative_confidence_ceiling), "volatile_pattern"


__all__ = [
    "compute_confidence",
    "derive_validation_state",
    "ACTIVE_VALIDATION_STATES",
    "HISTORICAL_VALIDATION_STATES",
    "RETRIEVAL_EXCLUDED_STATUSES",
]
