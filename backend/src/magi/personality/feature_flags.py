"""Helpers for resolving global personality runtime feature flags."""

from __future__ import annotations

from dataclasses import dataclass

from ..config import get_config


@dataclass(frozen=True, slots=True)
class PersonalityFeatureFlags:
    """Normalized runtime switches for personality memory and carryover features."""

    state_memory_enabled: bool
    state_transition_enabled: bool


def get_personality_feature_flags() -> PersonalityFeatureFlags:
    """Return normalized personality feature flags from global runtime config."""
    settings = get_config().agent.personality
    return PersonalityFeatureFlags(
        state_memory_enabled=settings.enable_state_memory,
        state_transition_enabled=settings.enable_state_transition,
    )
