"""Central assertion-family semantics for L2 cognition."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from magi import config


@dataclass(frozen=True, slots=True)
class AssertionFamilyPolicy:
    """Policy metadata shared by materialization, decay, and snapshots."""

    family: str
    description: str
    default_temporal_scope: str
    default_decay_policy: str
    snapshot_bucket: str
    value_i18n: str
    default_ttl_seconds: float | None = None


_FAMILY_POLICIES: dict[str, AssertionFamilyPolicy] = {
    "stress": AssertionFamilyPolicy(
        "stress",
        "Short-lived stress or pressure level grounded in user-authored evidence.",
        "daily",
        "time_window",
        "state",
        "controlled",
    ),
    "mood": AssertionFamilyPolicy(
        "mood",
        "Short-lived emotional state.",
        "session",
        "session_decay",
        "state",
        "controlled",
    ),
    "engagement": AssertionFamilyPolicy(
        "engagement",
        "Current attention, participation, or task engagement state.",
        "session",
        "session_decay",
        "state",
        "controlled",
    ),
    "trigger": AssertionFamilyPolicy(
        "trigger",
        "A stable factor that tends to cause a user state or strong reaction.",
        "stable",
        "evidence_only",
        "sensitive_triggers",
        "literal",
    ),
    "relationship_shift": AssertionFamilyPolicy(
        "relationship_shift",
        "Short-lived change in relationship state or social dynamics.",
        "session",
        "session_decay",
        "relationship",
        "literal",
    ),
    "group_atmosphere": AssertionFamilyPolicy(
        "group_atmosphere",
        "Short-lived tone of a group conversation or shared context.",
        "session",
        "session_decay",
        "context",
        "controlled",
    ),
    "public_sentiment": AssertionFamilyPolicy(
        "public_sentiment",
        "External or public sentiment about an entity, not the user's own preference.",
        "session",
        "session_decay",
        "public_sentiment",
        "controlled",
    ),
    "identity_profile": AssertionFamilyPolicy(
        "identity_profile",
        "Stable user identity facts such as name, birthday, age, or home location.",
        "stable",
        "evidence_only",
        "core_traits",
        "literal",
    ),
    "communication_profile": AssertionFamilyPolicy(
        "communication_profile",
        "How the user wants the assistant to address, respond to, or interact with them.",
        "stable",
        "evidence_only",
        "core_traits",
        "literal",
    ),
    "preference_profile": AssertionFamilyPolicy(
        "preference_profile",
        "Explicit likes, dislikes, affinities, and tastes.",
        "stable",
        "evidence_only",
        "preferences",
        "literal",
    ),
    "interest_profile": AssertionFamilyPolicy(
        "interest_profile",
        "Topics, domains, and subjects that hold the user's attention or interest.",
        "stable",
        "evidence_only",
        "preferences",
        "literal",
    ),
    "project_profile": AssertionFamilyPolicy(
        "project_profile",
        "Projects the user is actively building, maintaining, or contributing to.",
        "stable",
        "evidence_only",
        "core_traits",
        "literal",
    ),
    "goal_profile": AssertionFamilyPolicy(
        "goal_profile",
        "A concrete near-term goal or plan explicitly stated by the user.",
        "recent",
        "time_window",
        "context",
        "literal",
        default_ttl_seconds=30 * 24 * 60 * 60,
    ),
    "routine_profile": AssertionFamilyPolicy(
        "routine_profile",
        "Stable behavior patterns and rhythms such as recurring tools, times, or habits.",
        "stable",
        "evidence_only",
        "core_traits",
        "literal",
    ),
    "state_profile": AssertionFamilyPolicy(
        "state_profile",
        "Slowly changing user state that is more durable than mood or stress.",
        "stable",
        "evidence_only",
        "core_traits",
        "controlled",
    ),
}

ASSERTION_FAMILY_ALLOWLIST: frozenset[str] = frozenset(_FAMILY_POLICIES)


def get_assertion_family_policy(family: str | None) -> AssertionFamilyPolicy | None:
    """Return the canonical policy for an assertion family."""

    policy = _FAMILY_POLICIES.get(str(family or "").strip().casefold())
    if policy is None:
        return None
    if policy.family not in {
        "mood", "stress", "engagement", "group_atmosphere", "public_sentiment", "relationship_shift",
    }:
        return policy
    settings = config.get_config().agent.memory.l2.assertion
    ttl = {
        "mood": settings.mood_ttl_seconds,
        "stress": settings.stress_ttl_seconds,
        "engagement": settings.engagement_ttl_seconds,
    }.get(policy.family, settings.group_sentiment_ttl_seconds)
    return replace(policy, default_ttl_seconds=ttl)


def decorate_assertion_family_metadata(assertion: dict[str, Any]) -> dict[str, Any]:
    """Return an assertion payload enriched with family policy display metadata."""

    decorated = dict(assertion)
    policy = get_assertion_family_policy(str(decorated.get("trait_family") or ""))
    if policy is None:
        return decorated
    decorated["trait_value_i18n"] = policy.value_i18n
    decorated["assertion_family_snapshot_bucket"] = policy.snapshot_bucket
    decorated["assertion_family_description"] = policy.description
    return decorated


__all__ = [
    "ASSERTION_FAMILY_ALLOWLIST",
    "AssertionFamilyPolicy",
    "decorate_assertion_family_metadata",
    "get_assertion_family_policy",
]
