"""Assertion reconcile state and trait classification helpers."""

from __future__ import annotations

import time
from typing import Any, Dict

from .settings import (
    CONTRADICTED_CONFIDENCE_CEILING,
    USER_REJECTED_CONFIDENCE,
    assertion_float_setting,
)


def is_assertion_expired(assertion: Dict[str, Any], *, now: float | None = None) -> bool:
    expires_at = assertion.get("expires_at")
    if expires_at is None:
        return False
    current_time = float(now if now is not None else time.time())
    return float(expires_at) <= current_time


def engagement_value(value: str) -> float:
    normalized = value.strip().lower()
    if normalized in {"high", "engaged", "focused"}:
        return 0.9
    if normalized in {"low", "disengaged", "distant"}:
        return 0.2
    try:
        return float(normalized)
    except ValueError:
        return 0.5


def contradicted_confidence(*, current_confidence: float, hint_confidence: float, action: str) -> float:
    ceiling = assertion_float_setting(
        "contradicted_confidence_ceiling",
        CONTRADICTED_CONFIDENCE_CEILING,
    )
    floor = min(
        ceiling,
        assertion_float_setting("user_rejected_confidence", USER_REJECTED_CONFIDENCE),
    )
    base = current_confidence * ceiling
    if action == "mark_conflicted":
        return round(max(floor, min(base, ceiling)), 4)
    if action == "revalidate_only":
        return round(max(0.15, current_confidence * 0.75), 4)
    confidence_weight = 1.0 - min(max(hint_confidence, 0.0), 1.0) * 0.45
    return round(max(floor, min(current_confidence * confidence_weight, ceiling)), 4)


def recommend_snapshot_field(*, trait_name: str, status: str) -> str:
    if status not in {"stable", "corroborated"}:
        return "none"
    if trait_name.startswith(("preference.", "interest.")):
        return "preferences"
    if trait_name.startswith("trigger."):
        return "sensitive_triggers"
    if trait_name == "stress_level":
        return "core_traits" if status == "stable" else "current_stress_level"
    if trait_name == "mood":
        return "current_mood"
    if trait_name == "engagement":
        return "current_engagement"
    if trait_name.startswith("goal."):
        return "none"
    return "core_traits"
