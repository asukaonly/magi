"""Normalize personal assertion candidates and their durable identity before writing."""

from __future__ import annotations

import ast
import json
from typing import Any

from magi import config

from ...context_scope.models import normalize_context_scope
from ...source_event_governance import normalize_source_event_ids
from ..assertion_family_policy import get_assertion_family_policy
from ..corrections.fingerprints import (
    assertion_claim_fingerprint,
    assertion_slot_key,
    canonical_scope_json,
    scope_key,
)
from ..storage.utils import (
    MOMENTARY_TRAITS,
    normalize_store_entity_ref,
    normalize_store_entity_type,
)


def canonicalize_trait_value(value: Any) -> str:
    """Normalize structured assertion values into a stable serialized form."""
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)

    text = str(value)
    if not text.strip():
        return ""

    parsed: Any | None = None
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        try:
            parsed = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            parsed = None

    if isinstance(parsed, (list, dict)):
        return json.dumps(parsed, ensure_ascii=False, sort_keys=True)
    return text


def derive_trait_family(trait_name: str) -> str:
    normalized = trait_name.strip().lower()
    if normalized == "stress_level":
        return "stress"
    if normalized in {"mood", "annoyance", "irritation", "frustration"}:
        return "mood"
    if normalized == "engagement":
        return "engagement"
    if normalized.startswith("trigger."):
        return "trigger"
    if normalized == "taste_preference":
        return "preference_profile"
    if normalized.startswith("identity."):
        return "identity_profile"
    if normalized.startswith("communication."):
        return "communication_profile"
    if normalized.startswith("preference."):
        return "preference_profile"
    if normalized.startswith("interest."):
        return "interest_profile"
    if normalized.startswith("project."):
        return "project_profile"
    if normalized.startswith("goal."):
        return "goal_profile"
    if normalized.startswith("routine."):
        return "routine_profile"
    if normalized.startswith("state."):
        return "state_profile"
    return "preference_profile"


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def coerce_assertion_expires_at(
    value: Any,
    *,
    trait_family: str,
    trait_name: str,
    target_entity_id: str,
    anchor_at: float,
) -> float | None:
    if value is not None:
        return float(value)
    normalized_trait_name = trait_name.strip().lower()
    if target_entity_id and normalized_trait_name in MOMENTARY_TRAITS:
        return anchor_at + config.get_config().agent.memory.l2.assertion.momentary_ttl_seconds
    policy = get_assertion_family_policy(trait_family)
    if policy is not None and policy.default_ttl_seconds is not None:
        return anchor_at + policy.default_ttl_seconds
    return None


def _normalized_assertion_identity(
    candidate: dict[str, Any],
) -> dict[str, Any]:
    trait_name = str(candidate.get("trait_name", "")).strip()
    normalized_entity_type = normalize_store_entity_type(candidate.get("entity_type")) or "other"
    return {
        "entity_type": normalized_entity_type,
        "trait_family": str(candidate.get("trait_family", "")).strip().lower()
        or derive_trait_family(trait_name),
    }


def _normalized_assertion_target(candidate: dict[str, Any]) -> dict[str, Any]:
    target_entity_type = normalize_store_entity_type(candidate.get("target_entity_type")) or ""
    return {
        "target_entity_type": target_entity_type,
        "target_entity_id": (
            normalize_store_entity_ref(candidate.get("target_entity_id"), target_entity_type) or ""
        ),
        "target_scope": str(candidate.get("target_scope", "global")).strip() or "global",
        "temporal_scope": str(candidate.get("temporal_scope", "session")).strip() or "session",
    }


def _normalized_assertion_context(
    candidate: dict[str, Any],
    normalized_candidate: dict[str, Any],
    *,
    now: float,
) -> dict[str, Any]:
    decay_anchor_at = float(
        candidate.get("decay_anchor_at", candidate.get("last_validated_at", now)) or now
    )
    trait_name = str(candidate.get("trait_name", "")).strip()
    raw_target_window = candidate.get("target_window")
    target_window = dict(raw_target_window) if isinstance(raw_target_window, dict) else {}
    return {
        "decay_policy": _optional_text(candidate.get("decay_policy")),
        "decay_anchor_at": decay_anchor_at,
        "context_ref_id": _optional_text(candidate.get("context_ref_id")) or "",
        "expires_at": coerce_assertion_expires_at(
            candidate.get("expires_at"),
            trait_family=normalized_candidate["trait_family"],
            trait_name=trait_name,
            target_entity_id=normalized_candidate["target_entity_id"],
            anchor_at=decay_anchor_at,
        ),
        "memory_subdomain": str(candidate.get("memory_subdomain", "")).strip() or "",
        "natural_summary": str(candidate.get("natural_summary", "") or "").strip()[:500],
        "semantic_lineage_key": str(candidate.get("semantic_lineage_key") or "").strip(),
        "target_window_json": json.dumps(
            target_window,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ),
    }


def _normalized_assertion_governance(candidate: dict[str, Any]) -> dict[str, Any]:
    raw_scope = candidate.get("scope")
    scope = normalize_context_scope(raw_scope if raw_scope is not None else {})
    semantic_route_slot_key = str(candidate.get("semantic_route_slot_key") or "").strip()
    slot_key_value = semantic_route_slot_key or assertion_slot_key(
        entity_type=str(candidate["entity_type"]),
        entity_id=str(candidate["entity_id"]),
        trait_name=str(candidate.get("trait_name") or ""),
        target_entity_id=str(candidate["target_entity_id"]),
    )
    scope_key_value = scope_key(scope)
    return {
        "slot_key": slot_key_value,
        "claim_fingerprint": assertion_claim_fingerprint(
            slot_key_value=slot_key_value,
            trait_value=candidate.get("trait_value"),
            scope_key_value=scope_key_value,
        ),
        "scope": scope,
        "scope_key": scope_key_value,
        "scope_json": canonical_scope_json(scope),
    }


def normalize_assertion_candidate(
    candidate: dict[str, Any],
    *,
    now: float,
) -> dict[str, Any]:
    """Prepare an assertion candidate for durable L2 upsert decisions."""
    normalized_candidate = dict(candidate)
    normalized_candidate.update(_normalized_assertion_identity(candidate))
    normalized_candidate.update(_normalized_assertion_target(candidate))
    normalized_candidate.update(
        _normalized_assertion_context(candidate, normalized_candidate, now=now)
    )
    normalized_candidate["evidence_events"] = list(normalize_source_event_ids(candidate.get("evidence_events") or ()))
    normalized_candidate["trait_value"] = canonicalize_trait_value(candidate.get("trait_value"))
    normalized_candidate.update(_normalized_assertion_governance(normalized_candidate))
    return normalized_candidate


_TEMPORAL_SCOPE_STRENGTH = {
    "momentary": 0,
    "session": 1,
    "recent": 2,
    "persistent": 3,
    "stable": 3,
}
_DECAY_POLICY_STRENGTH = {
    "session_decay": 0,
    "standard_decay": 1,
    "evidence_only": 2,
    "none": 3,
}


def same_value_lifecycle_candidate(
    existing: Any,
    candidate: dict[str, Any],
) -> dict[str, Any]:
    """Merge lifecycle fields without shortening an established horizon."""

    merged = dict(candidate)
    existing_scope = str(existing["temporal_scope"] or "session").strip().casefold()
    candidate_scope = str(candidate.get("temporal_scope") or "session").strip().casefold()
    existing_scope_strength = _TEMPORAL_SCOPE_STRENGTH.get(existing_scope, 0)
    candidate_scope_strength = _TEMPORAL_SCOPE_STRENGTH.get(candidate_scope, 0)

    if existing_scope_strength > candidate_scope_strength:
        for field_name in (
            "temporal_scope",
            "decay_policy",
            "decay_anchor_at",
            "expires_at",
        ):
            merged[field_name] = existing[field_name]
        return merged
    if existing_scope_strength < candidate_scope_strength:
        return merged

    merged["temporal_scope"] = existing["temporal_scope"]
    existing_decay = _decay_policy_strength(
        existing["decay_policy"],
        temporal_scope=existing_scope,
    )
    candidate_decay = _decay_policy_strength(
        candidate.get("decay_policy"),
        temporal_scope=candidate_scope,
    )
    if existing_decay >= candidate_decay:
        merged["decay_policy"] = existing["decay_policy"]
        merged["decay_anchor_at"] = max(
            float(existing["decay_anchor_at"] or 0.0),
            float(candidate.get("decay_anchor_at") or 0.0),
        )
    merged["expires_at"] = _later_existing_expiry(
        existing["expires_at"],
        candidate.get("expires_at"),
    )
    return merged


def _decay_policy_strength(value: Any, *, temporal_scope: str) -> int:
    normalized = str(value or "").strip().casefold()
    if not normalized:
        return 3 if _TEMPORAL_SCOPE_STRENGTH.get(temporal_scope, 0) >= 3 else -1
    return _DECAY_POLICY_STRENGTH.get(normalized, -1)


def _later_existing_expiry(existing: Any, candidate: Any) -> float | None:
    if existing is None:
        return None
    if candidate is None:
        return float(existing)
    return max(float(existing), float(candidate))
