"""Distinguish the user's tentative subject from a confirmed reference."""

from __future__ import annotations

import pytest

from magi.api.routers import personality_config  # noqa: F401
from magi.api.services.personality_generation_intent import normalize_persona_intent_resolution


def _candidate(context: str | None = None, confidence: float = 0.88) -> dict[str, object]:
    return {
        "source_kind": "public_person_reference",
        "name": "Sunny",
        "context": context,
        "confidence": confidence,
    }


def test_account_context_keeps_distinct_candidates_and_deduplicates_spacing() -> None:
    resolution = normalize_persona_intent_resolution({
        "status": "resolved",
        "confidence": 0.99,
        "candidates": [_candidate("Channel A"), _candidate("CHANNEL  A"), _candidate("Channel B")],
    })
    assert resolution.status == "ambiguous"
    assert [item.context for item in resolution.candidates] == ["Channel A", "Channel B"]
    assert resolution.requires_confirmation
    assert resolution.selected_candidate_id is None


@pytest.mark.parametrize(("status", "candidate", "confidence"), [
    ("unknown", _candidate(), 1.0),
    ("ambiguous", _candidate(), 1.0),
    ("original", _candidate(), 0.95),
    ("resolved", _candidate(confidence=0.01), 0.9),
    ("resolved", _candidate(), 0.04),
    ("resolved", _candidate(confidence=float("nan")), 1.0),
    ("resolved", _candidate("x" * 1001), 0.9),
    ("original", {"name": "unclassified"}, 1.0),
])
def test_uncertain_or_inconsistent_resolution_never_autoselects(
    status: str, candidate: dict[str, object], confidence: float,
) -> None:
    result = normalize_persona_intent_resolution({
        "status": status, "candidates": [candidate], "confidence": confidence,
    })
    assert result.status == "unknown"
    assert result.selected_candidate_id is None
    assert result.requires_confirmation


def test_context_retains_the_full_public_account_clue() -> None:
    clue = "x" * 985 + " @blue"
    result = normalize_persona_intent_resolution({
        "status": "resolved", "candidates": [_candidate(clue)], "confidence": 1.0,
        "explicit_constraints": ["Do not impersonate.", "Do not impersonate.", None],
    })
    assert result.status == "resolved" and result.requires_confirmation
    assert result.candidates[0].context == clue
    assert result.explicit_constraints == ["Do not impersonate."]


def test_confident_traits_only_description_remains_original() -> None:
    result = normalize_persona_intent_resolution({"status": "original", "candidates": [], "confidence": 0.99})
    assert result.status == "original"
    assert not result.requires_confirmation
