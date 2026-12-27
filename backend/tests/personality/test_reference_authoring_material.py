"""Authoring stages receive grounded behavioral material within the selected scope."""

from __future__ import annotations

from typing import Any

import pytest

from magi.api.routers.personality_config_schemas import PersonaGenerationIntentModel
from magi.api.services.personality_generation.prompting import (
    _base_user_prompt,
    _integration_user_prompt,
    _module_user_prompt,
)
from magi.api.services.personality_generation.reference import _reference_profile_user_prompt


def _intent(
    kind: str = "fictional_reference", *, description_only: bool = False
) -> PersonaGenerationIntentModel:
    return PersonaGenerationIntentModel.model_validate(
        {
            "source_kind": kind,
            "reference": {"name": "Selected", "source_kind": kind, "user_confirmed": True},
            "reference_focus": "How they change their mind",
            "explicit_constraints": ["Leave their occupation out"],
            "description_only": description_only,
            "fidelity_level": "traits"
            if description_only or kind != "fictional_reference"
            else "natural",
            "expression_level": "balanced",
            "research": {
                "preference": "disabled"
                if description_only or kind == "private_person_reference"
                else "auto"
            },
        }
    )


def _material() -> dict[str, Any]:
    return {
        "reference": {"name": "Selected"},
        "evidence_by_dimension": {
            key: [{"claim": text, "source_ids": [f"source-{key}"], "confidence": 0.88}]
            for key, text in {
                "interaction_patterns": "Listens for dissent.",
                "contrast_contexts": "Reconsidered under pressure.",
                "judgment_patterns": "Prioritizes consent.",
                "signature_markers": "Rare marker.",
            }.items()
        },
        "dimensions": {
            "interaction_patterns": ["Displaced guess."],
            "speech_rhythm": ["Tentative cadence."],
        },
        "confidence_by_dimension": {"speech_rhythm": "low"},
        "unknowns": ["Unknown childhood."],
    }


def _prompts(intent: PersonaGenerationIntentModel, material: dict[str, Any]) -> dict[str, str]:
    return {
        "base": _base_user_prompt("Selected", "English", None, intent, material),
        "integrate": _integration_user_prompt(
            "Selected", "English", {}, intent, reference_profile=material
        ),
        **{
            stage: _module_user_prompt(
                "Selected", "English", {}, None, "Module", intent, material, stage
            )
            for stage in ("registers", "dynamics", "bootstrap", "appearance")
        },
    }


def test_behavioral_stages_see_choices_relationships_and_contrasts_without_promoting_guesses() -> (
    None
):
    prompts = _prompts(_intent(), _material())
    for stage, prompt in prompts.items():
        assert "How they change their mind" in prompt and "Leave their occupation out" in prompt
        assert "Displaced guess." not in prompt
        if stage == "appearance":
            assert "Listens for dissent." not in prompt
            continue
        assert "Listens for dissent." in prompt and "source-interaction_patterns" in prompt
        assert "Reconsidered under pressure." in prompt and "source-contrast_contexts" in prompt
        assert "Prioritizes consent." in prompt and "source-judgment_patterns" in prompt
    assert "Rare marker." not in prompts["base"] and "Rare marker." in prompts["dynamics"]
    assert "Tentative cadence." in prompts["base"] and '"speech_rhythm": "low"' in prompts["base"]


@pytest.mark.parametrize(
    "kind", ["public_person_reference", "fictional_reference", "private_person_reference"]
)
def test_input_only_stages_hide_accidentally_supplied_profiles(kind: str) -> None:
    intent = _intent(kind, description_only=kind != "private_person_reference")
    for prompt in _prompts(intent, _material()).values():
        assert "How they change their mind" in prompt
        assert "Unknown childhood." not in prompt
        assert "Listens for dissent." not in prompt
        assert "Tentative cadence." not in prompt
        assert "parametric_prior" not in prompt


def test_faithful_and_unresolved_material_never_import_parametric_suggestions() -> None:
    faithful = _intent().model_copy(update={"fidelity_level": "faithful"})
    for prompt in _prompts(faithful, _material()).values():
        assert "Tentative cadence." not in prompt
    for prompt in _prompts(_intent(), {**_material(), "user_input_only": True}).values():
        assert "Listens for dissent." not in prompt
        assert "Tentative cadence." not in prompt
        assert "Unknown childhood." not in prompt


@pytest.mark.parametrize("kind", ["fictional_reference", "public_person_reference"])
@pytest.mark.parametrize("description_only", [True, False])
@pytest.mark.parametrize("expression", ["low", "balanced", "high_contextual"])
def test_a_single_borrowed_trait_can_inspire_an_independent_character(
    kind: str, description_only: bool, expression: str
) -> None:
    draft = _intent(kind, description_only=description_only).model_dump()
    draft.update(fidelity_level="traits", expression_level=expression)
    intent = PersonaGenerationIntentModel.model_validate(draft)
    prompts = _prompts(intent, _material())
    for prompt in prompts.values():
        assert "# Independent character" in prompt
        assert "edited reference_focus take precedence" in prompt
        assert "Preserve explicit prohibitions" in prompt
        assert "If the user explicitly limits the new character" in prompt
        assert f'"expression_level": "{expression}"' in prompt
        if description_only:
            assert "Never fill in the source" in prompt
            assert "Prioritizes consent." not in prompt
    assert "two equally plausible people" in prompts["base"]
    assert "retain both sides and what brings out the change" in prompts["base"]
    assert "want different things for themselves" in prompts["base"]
    assert "new character's independent point of view" in prompts["integrate"]
    assert "Read identity_core, idiolect and chat behavior alone" in prompts["integrate"]
    assert "confine it to one example" in prompts["integrate"]
    assert "Do not add a motive or wider personality" not in prompts["integrate"]
    if not description_only:
        prior = _reference_profile_user_prompt("Keep their voice", "English", intent)
        assert "# Independent character" not in prior
        assert "leave unrelated dimensions empty" in prior


@pytest.mark.parametrize(("kind", "fidelity", "expected"), [
    ("private_person_reference", "traits", "Use only characteristics the user supplied."),
    ("fictional_reference", "natural", "Keep the selected fictional character's identity"),
    ("fictional_reference", "faithful", "Stay within verified behavior"),
    ("public_person_reference", "faithful", "Stay within verified behavior"),
])
def test_other_directions_do_not_authorize_an_independent_character(
    kind: str, fidelity: str, expected: str
) -> None:
    draft = _intent(kind).model_dump()
    draft["fidelity_level"] = fidelity
    prompts = _prompts(PersonaGenerationIntentModel.model_validate(draft), _material())
    for prompt in prompts.values():
        assert expected in prompt and "# Independent character" not in prompt
        assert "two equally plausible people" not in prompt
    assert "Do not add a motive or wider personality" in prompts["integrate"]


@pytest.mark.parametrize(
    ("language", "values", "shift"),
    [
        ("Chinese", "在意的事 · 靠自己的眼睛", "情境变化 · 线索矛盾 → 愿意等一等"),
        ("English", "Values · Patience", "Shift · Conflicting clues → Willing to wait"),
    ],
)
def test_review_shows_a_final_priority_and_reaction_without_reclassifying_them(
    language: str,
    values: str,
    shift: str,
) -> None:
    from magi.api.routers.personality_config_schemas import PersonalityConfigModel
    from magi.api.services.personality_generation.reference_review import build_reference_review
    from magi.personality.reference_research.models import ReferenceDossier

    dossier = ReferenceDossier(
        reference_fingerprint="confirmed",
        identity_status="unverified",
        grounding_status="disabled",
        research_level="none",
    )
    when, reaction = shift.split(" · ", 1)[1].split(" → ")
    config = PersonalityConfigModel.model_validate(
        {
            "name": "Demo",
            "identity_core": {
                "identity_statement": "A character",
                "values_loved": [values.split(" · ", 1)[1]],
                "attention_biases": ["An overlooked object"],
            },
            "idiolect": {"sentence_style": "Gentle"},
            "registers": {"chat": {"behavior": "Reflects on a detail"}},
            "situational_shifts": [
                {"when": "Emergency", "shift": "Safety first", "serious_clamp": True},
                {"when": when, "shift": reaction},
            ],
            "bootstrap": {"opening_line": "Hi"},
        }
    )
    result = build_reference_review(dossier, None, config, language)
    assert result is not None
    assert len(result.adaptations) == 8
    assert values in result.adaptations and shift in result.adaptations
    assert all("Emergency" not in text for text in result.adaptations)
    assert not result.model_inferences and not result.profile_dimensions and not result.evidence
    assert not dossier.adaptations
