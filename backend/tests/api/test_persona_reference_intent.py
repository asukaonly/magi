"""Distinguish the user's tentative subject from a confirmed reference."""

from __future__ import annotations

import pytest

from magi.api.routers import personality_config
from magi.api.services.personality_generation_intent import normalize_persona_intent_resolution


def _candidate(context: str | None = None, confidence: float = 0.88) -> dict[str, object]:
    return {
        "source_kind": "public_person_reference",
        "name": "Sunny",
        "context": context,
        "confidence": confidence,
    }


def test_only_user_words_can_prefill_the_editable_borrowing_focus() -> None:
    focus = "会等那个没说完的人"
    result = normalize_persona_intent_resolution({
        "status": "resolved", "confidence": 1.0, "candidates": [_candidate(focus)],
        "reference_focus": focus,
        "explicit_constraints": [focus, "别猜测私生活"],
    }, description=f"喜欢 Sunny {focus}，别猜测私生活")
    assert result.reference_focus == focus
    assert result.explicit_constraints == ["别猜测私生活"]
    assert result.candidates[0].context is None
    assert result.requires_confirmation


@pytest.mark.parametrize("value", [None, [], "Sunny", "model invented a preference", "x" * 501])
def test_unusable_focus_suggestions_do_not_change_the_reference(value: object) -> None:
    result = normalize_persona_intent_resolution({
        "status": "resolved", "confidence": 1.0, "candidates": [_candidate()],
        "reference_focus": value,
    }, description="Sunny " + "x" * 501)
    assert result.status == "resolved"
    assert result.reference_focus == ""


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


def test_native_spellings_require_public_confirmation_and_are_distinct_from_primary() -> None:
    candidate = {
        **_candidate(), "aliases": ["Sunny", "S", "s", " ", 42, "晴"],
        "work_title": "Full Sun", "work_aliases": ["Full Sun", "日光"],
    }
    result = normalize_persona_intent_resolution({
        "status": "resolved", "confidence": 0.91, "candidates": [candidate],
    })
    assert result.requires_confirmation
    assert result.candidates[0].aliases == ["S", "晴"]
    assert result.candidates[0].work_aliases == ["日光"]
    private = normalize_persona_intent_resolution({
        "status": "resolved", "confidence": 0.91,
        "candidates": [{**candidate, "source_kind": "private_person_reference"}],
    })
    assert private.candidates[0].aliases == private.candidates[0].work_aliases == []


@pytest.mark.asyncio
async def test_identity_check_receives_only_confirmed_spellings(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from magi.personality.reference_research import ReferenceIdentityVerification

    verify = AsyncMock(return_value=ReferenceIdentityVerification(status="unverified"))
    monkeypatch.setattr(personality_config, "verify_reference_identity", verify)
    request = personality_config.PersonaIdentityVerifyRequest(
        description="Private creative focus must stay out of the search",
        reference={
            "source_kind": "fictional_reference", "name": "Sunny",
            "work_title": "Full Sun", "work_aliases": ["日光"], "aliases": ["晴"],
            "context": "x" * 501, "user_confirmed": True,
        },
    )
    await personality_config.verify_personality_reference_identity(request)
    submitted = verify.await_args.args[0]
    assert submitted.aliases == ["晴"]
    assert submitted.work_aliases == ["日光"]
    assert submitted.context == "x" * 501
    assert request.description not in str(verify.await_args)
