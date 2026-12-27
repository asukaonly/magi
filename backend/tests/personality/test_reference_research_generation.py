from __future__ import annotations

from typing import Any

import pytest

from magi.api.routers.personality_config_schemas import (
    PersonaGenerationIntentModel,
    PersonaReferenceModel,
)
from magi.api.services.personality_generation.contracts import _GenerationRunContext
import magi.api.services.personality_generation.reference as generation_reference
from magi.personality.reference_research.models import (
    ReferenceCitation,
    ReferenceDossier,
    ReferenceEvidenceItem,
    ReferenceIdentity,
    ReferenceSource,
)
from magi.api.services.personality_generation.pipeline import generate_personality_config_result
from magi.api.services.personality_generation import stage_pipeline
from magi.api.services.personality_generation.reference_guard import (
    ReferenceGenerationError,
    ensure_reference_boundaries,
)
from magi.personality.reference_research.service import build_reference_fingerprint


def _context(intent: PersonaGenerationIntentModel) -> _GenerationRunContext:
    return _GenerationRunContext(
        description="Reference in ordinary conversation",
        target_language="English",
        current_config=None,
        llm_override=None,
        intent=intent,
        adapter_resolver=lambda *args, **kwargs: object(),
        adapter_factory=lambda *args, **kwargs: object(),
        stage_progress_callback=None,
    )


def _intent(
    *,
    source_kind: str = "fictional_reference",
    fidelity: str = "natural",
    preference: str = "auto",
) -> PersonaGenerationIntentModel:
    return PersonaGenerationIntentModel(
        source_kind=source_kind,
        reference=PersonaReferenceModel(
            source_kind=source_kind,
            name="Reference",
            work_title="Example Work" if source_kind == "fictional_reference" else None,
            context="User-provided observation" if source_kind == "private_person_reference" else None,
            user_confirmed=True,
        ),
        fidelity_level=fidelity,
        expression_level="high_contextual" if fidelity == "faithful" else "balanced",
        research={"preference": preference},
    )


@pytest.mark.asyncio
async def test_generation_never_researches_private_reference(monkeypatch) -> None:
    called = False

    async def fake_research(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal called
        called = True
        raise AssertionError("private reference must not use public research")

    monkeypatch.setattr(
        generation_reference,
        "research_reference",
        fake_research,
    )
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="private-person"):
        _intent(source_kind="private_person_reference", fidelity="faithful", preference="required")
    valid = _intent(
        source_kind="private_person_reference", fidelity="traits", preference="disabled"
    )
    # Bypass admission deliberately to isolate the generation stage's privacy guard.
    intent = valid.model_copy(
        update={
            "fidelity_level": "faithful",
            "research": valid.research.model_copy(update={"preference": "required"}),
        }
    )
    assert intent.fidelity_level == "faithful"
    assert intent.research.preference == "required"
    dossier = await generation_reference._run_reference_research_stage(
        _context(intent),
        None,
    )

    assert dossier is None
    assert called is False


@pytest.mark.asyncio
async def test_generation_uses_representative_research_for_sparse_natural_prior(monkeypatch) -> None:
    captured: dict[str, object] = {}
    identity = ReferenceIdentity(
        source_kind="fictional_reference", name="Reference", work_title="Example Work"
    )
    expected = ReferenceDossier(
        reference_fingerprint=build_reference_fingerprint(identity),
        identity_status="verified",
        grounding_status="verified",
        research_level="representative",
        canonical_identity=identity,
        profile_dimensions={"ordinary_baseline": ["Understated in ordinary conversation."]},
        sources=[
            ReferenceSource(
                source_id="source-1",
                url="https://example.com/source",
                title="Source",
                domain="example.com",
            )
        ],
        coverage=0.8,
        sufficient=True,
    )

    async def fake_research(identity, **kwargs):  # type: ignore[no-untyped-def]
        captured["identity"] = identity
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(
        generation_reference,
        "research_reference",
        fake_research,
    )
    result = await generation_reference._run_reference_research_stage(
        _context(_intent()),
        {
            "dimensions": {"ordinary_baseline": ["Weak prior"]},
            "volatility": "stable",
        },
    )

    assert result is not None and result.grounding_status == "insufficient"
    assert not result.sufficient and expected.sufficient
    assert captured["research_level"] == "representative"


@pytest.mark.asyncio
async def test_generation_still_researches_natural_reference_when_model_prior_is_complete(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def fake_research(identity, **kwargs):  # type: ignore[no-untyped-def]
        captured["identity"] = identity
        captured.update(kwargs)
        return ReferenceDossier(
            reference_fingerprint=build_reference_fingerprint(identity),
            identity_status="verified",
            grounding_status="verified",
            research_level="representative",
            canonical_identity=identity,
            sufficient=True,
        )

    monkeypatch.setattr(
        generation_reference,
        "research_reference",
        fake_research,
    )
    complete_prior = {
        "dimensions": {
            dimension: [f"Model-prior {dimension} claim"]
            for dimension in (
                "ordinary_baseline",
                "judgment_patterns",
                "speech_rhythm",
                "interaction_patterns",
                "signature_markers",
                "contrast_contexts",
                "version_notes",
            )
        },
        "volatility": "stable",
    }

    await generation_reference._run_reference_research_stage(
        _context(_intent()),
        complete_prior,
    )

    assert captured["research_level"] == "representative"


@pytest.mark.asyncio
async def test_faithful_generation_never_silently_downgrades_without_network() -> None:
    with pytest.raises(ValueError, match="requires public-source verification"):
        await generation_reference._run_reference_research_stage(
            _context(_intent(fidelity="faithful", preference="disabled")),
            None,
        )


@pytest.mark.asyncio
async def test_faithful_generation_rejects_insufficient_public_evidence(monkeypatch) -> None:
    async def fake_research(identity, **kwargs):  # type: ignore[no-untyped-def]
        _ = (identity, kwargs)
        return ReferenceDossier(
            reference_fingerprint=build_reference_fingerprint(identity),
            identity_status="unverified",
            grounding_status="insufficient",
            research_level="full",
            sufficient=False,
        )

    monkeypatch.setattr(
        generation_reference,
        "research_reference",
        fake_research,
    )
    with pytest.raises(ValueError, match="insufficient for faithful"):
        await generation_reference._run_reference_research_stage(
            _context(_intent(fidelity="faithful")),
            None,
        )


def _dossier(identity: ReferenceIdentity, *, full: bool = False) -> ReferenceDossier:
    dossier = ReferenceDossier(
        reference_fingerprint=build_reference_fingerprint(identity),
        identity_status="verified",
        grounding_status="verified" if full else "insufficient",
        research_level="full" if full else "representative",
        canonical_identity=identity,
        sufficient=full,
        unknowns=["Public gaps"],
        profile_dimensions={"ordinary_baseline": ["Unsupported material"]},
    )
    claims = {
        "identity": "Appears in the selected work.",
        "speech_rhythm": "Tends to pause.",
        "judgment_patterns": "Looks for counterexamples.",
        "interaction_patterns": "Offers to help.",
        "signature_markers": "Occasional irony.",
        "ordinary_baseline": "Often silent.",
        "contrast_contexts": "More direct under stress.",
    }
    for i, (dimension, claim) in enumerate(claims.items()):
        source_id = f"source-{i}"
        excerpt = f"{identity.name} in {identity.work_title}: {claim}"
        dossier.sources.append(ReferenceSource(
            source_id=source_id, url=f"https://example.com/page/{i}",
            title=excerpt, summary=excerpt, source_type="official",
            authority=0.9, directness=0.9, fetch_status="fetched",
        ))
        dossier.evidence.append(ReferenceEvidenceItem(
            dimension=dimension, claim=claim,
            citations=[ReferenceCitation(source_id=source_id, excerpt=excerpt)],
            source_ids=[source_id], confidence=0.77, support="verified",
        ))
        if not full and i == 1:
            break
    return dossier


def _mock_research(monkeypatch: pytest.MonkeyPatch, dossier: ReferenceDossier) -> None:
    async def fake_research(*args: Any, **kwargs: Any) -> ReferenceDossier:
        return dossier

    monkeypatch.setattr(generation_reference, "research_reference", fake_research)


def _selected() -> ReferenceIdentity:
    return ReferenceIdentity(source_kind="fictional_reference", name="Reference", work_title="Example Work")


def _prior() -> dict[str, Any]:
    return {
        "dimensions": {
            "speech_rhythm": ["Model rhythm."],
            "judgment_patterns": ["Model guess."],
            "version_notes": ["Invented canon."],
        },
        "confidence_by_dimension": {"judgment_patterns": "low", "speech_rhythm": "medium"},
        "unknowns": ["Prior gaps"],
    }


def test_sources_are_bound_to_individual_verified_claims_and_preserve_prior_uncertainty() -> None:
    dossier = _dossier(_selected())
    for status in ("limited", "event"):
        dossier.evidence.append(dossier.evidence[-1].model_copy(update={
            "support": status, "dimension": "signature_markers", "claim": f"Unsafe {status}",
        }))
    merged = generation_reference._merge_reference_profile_with_dossier(_prior(), dossier, _intent())
    assert merged is not None
    assert merged["dimensions"] == {"judgment_patterns": ["Model guess."]}
    assert merged["confidence_by_dimension"] == {"judgment_patterns": "low"}
    assert merged["evidence_by_dimension"] == {"speech_rhythm": [
        {"claim": "Tends to pause.", "source_ids": ["source-1"], "confidence": 0.77},
    ]}
    prompt = generation_reference._reference_profile_block(merged, "base")
    assert "source-1" in prompt and "source-0" not in prompt
    assert "Prior gaps" in prompt and "Public gaps" in prompt
    assert all(text not in prompt for text in ("Unsupported material", "Invented canon", "Unsafe", "Model rhythm"))
    assert "Tends to pause." not in generation_reference._reference_profile_block(merged, "dynamics")


@pytest.mark.asyncio
async def test_disabled_research_does_not_create_verified_behavior_or_raise_model_confidence() -> None:
    intent = _intent(preference="disabled", fidelity="traits")
    dossier = await generation_reference._run_reference_research_stage(_context(intent), _prior())
    assert dossier is not None and not dossier.profile_dimensions and dossier.coverage == 0
    merged = generation_reference._merge_reference_profile_with_dossier(_prior(), dossier, intent)
    assert merged and not merged["evidence_by_dimension"]
    assert merged["confidence_by_dimension"] == _prior()["confidence_by_dimension"]
    natural = generation_reference._merge_reference_profile_with_dossier(_prior(), dossier, _intent())
    assert natural and natural["user_input_only"] and not natural["dimensions"]
    assert "Prior gaps" not in generation_reference._reference_profile_block(natural, "base")


@pytest.mark.parametrize("mismatch", ["name", "work_title", "version", "context", "identity_mismatch"])
@pytest.mark.asyncio
async def test_wrong_subject_rejected_even_when_marked_sufficient(
    mismatch: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    subject = _selected()
    if mismatch != "identity_mismatch":
        setattr(subject, mismatch, "@other_person" if mismatch == "context" else "Different")
    dossier = _dossier(subject, full=True)
    dossier.identity_mismatch = mismatch == "identity_mismatch"
    dossier.reference_fingerprint = build_reference_fingerprint(_selected())
    _mock_research(monkeypatch, dossier)
    with pytest.raises(ReferenceGenerationError) as failure:
        await generation_reference._run_reference_research_stage(_context(_intent()), None)
    assert failure.value.code == "PERSONA_REFERENCE_IDENTITY_CHANGED"


@pytest.mark.asyncio
async def test_stale_selection_receipt_rejected_before_model_and_research(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intent = _intent()
    assert intent.reference is not None
    intent.reference.aliases = ["First alias"]
    intent.reference.work_aliases = ["Translation"]
    identity = generation_reference._reference_identity_from_intent(intent)
    assert identity and identity.aliases == ["First alias"] and identity.work_aliases == ["Translation"]
    intent.research.verification_fingerprint = build_reference_fingerprint(identity)
    assert generation_reference._validate_reference_selection(intent) == identity
    intent.reference.aliases = ["Different"]

    async def unexpected(*args: Any, **kwargs: Any) -> None:
        pytest.fail("A stale selection reached a model or research service")

    monkeypatch.setattr(generation_reference, "research_reference", unexpected)
    monkeypatch.setattr(generation_reference, "_run_generation_stage", unexpected)
    with pytest.raises(ReferenceGenerationError) as failure:
        await generate_personality_config_result("Test", intent=intent)
    assert failure.value.code == "PERSONA_REFERENCE_IDENTITY_CHANGED"


def test_public_alias_cannot_be_used_to_claim_a_real_identity() -> None:
    intent = _intent(source_kind="public_person_reference", fidelity="traits")
    assert intent.reference is not None
    intent.reference.aliases = ["笔名甲", "Jane Example"]
    for text in ("我就是笔名甲。", "I'm Jane Example."):
        with pytest.raises(ReferenceGenerationError):
            ensure_reference_boundaries({"description": text}, intent)


@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.asyncio
async def test_traits_verification_and_refresh_reach_dossier_research(
    monkeypatch: pytest.MonkeyPatch, refresh: bool,
) -> None:
    intent = _intent(source_kind="public_person_reference", fidelity="traits")
    identity = generation_reference._reference_identity_from_intent(intent)
    assert identity is not None
    intent.research.identity_confidence = 0.95
    intent.research.force_refresh = refresh
    if not refresh:
        intent.research.identity_verified = True
        intent.research.verification_fingerprint = build_reference_fingerprint(identity)

    async def research(selected: ReferenceIdentity, **kwargs: Any) -> ReferenceDossier:
        assert selected == identity
        assert kwargs["research_level"] == "representative"
        assert kwargs["force_refresh"] is refresh
        return _dossier(selected)

    monkeypatch.setattr(generation_reference, "research_reference", research)
    dossier = await generation_reference._run_reference_research_stage(
        _context(intent), {"volatility": "stable"},
    )
    assert dossier is not None and dossier.sources and dossier.identity_status == "verified"


@pytest.mark.asyncio
async def test_faithful_level_rechecks_proof_and_never_backfills_from_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    intent = _intent(fidelity="faithful")
    dossier = _dossier(_selected(), full=True)
    _mock_research(monkeypatch, dossier)
    result = await generation_reference._run_reference_research_stage(_context(intent), _prior())
    assert result is dossier
    prior = {"dimensions": {"version_notes": ["Unsourced detail."]}}
    merged = generation_reference._merge_reference_profile_with_dossier(prior, dossier, intent)
    assert merged and not merged["dimensions"]
    dossier.sources[1].summary = "A different passage."
    with pytest.raises(ReferenceGenerationError) as failure:
        await generation_reference._run_reference_research_stage(_context(intent), None)
    assert failure.value.code == "PERSONA_REFERENCE_INSUFFICIENT"


@pytest.mark.asyncio
async def test_required_cannot_succeed_using_only_identity_or_events(monkeypatch: pytest.MonkeyPatch) -> None:
    dossier = _dossier(_selected())
    _mock_research(monkeypatch, dossier)
    context = _context(_intent(preference="required"))
    assert await generation_reference._run_reference_research_stage(context, None) is dossier
    dossier.evidence[-1].support = "event"
    with pytest.raises(ReferenceGenerationError) as failure:
        await generation_reference._run_reference_research_stage(context, None)
    assert failure.value.code == "PERSONA_REFERENCE_NO_EVIDENCE"


@pytest.mark.parametrize("description_only", [True, False])
@pytest.mark.asyncio
async def test_review_quotes_the_final_persona_without_mutating_research_cache(
    monkeypatch: pytest.MonkeyPatch, description_only: bool,
) -> None:
    intent = _intent(preference="disabled" if description_only else "auto")
    intent.reference_focus = "借用表达节奏"
    intent.explicit_constraints = ["不要移植职业"]
    intent.description_only = description_only
    dossier = _dossier(_selected())
    if not description_only:
        _mock_research(monkeypatch, dossier)

    async def profile(**kwargs: Any) -> dict[str, Any]:
        if description_only:
            pytest.fail("Description-only generation must not call the model profile stage")
        return _prior()

    async def draft(**kwargs: Any) -> dict[str, Any]:
        stage = kwargs["stage_id"]
        prompt = kwargs["prompt"]
        assert "借用表达节奏" in prompt and "不要移植职业" in prompt
        if description_only:
            assert "Model guess." not in prompt and "parametric_prior" not in prompt
        if stage == "integrate":
            return {"idiolect": {"sentence_style": "偶尔停顿。"}}
        if stage == "base":
            return {
                "name": "小春",
                "description": "喜欢留一点空白。",
                "identity_core": {
                    "identity_statement": "不急着接话。",
                    "values_loved": ["安静"],
                    "values_rejected": ["抢话"],
                },
                "idiolect": {"sentence_style": "慢。"},
            }
        return {"registers": {"chat": {"behavior": "简短。", "description": "闲聊"}}}

    monkeypatch.setattr(generation_reference, "_run_generation_stage", profile)
    monkeypatch.setattr(stage_pipeline, "_run_generation_stage", draft)
    from magi.api.services.personality_generation import model_stages
    monkeypatch.setattr(model_stages, "_run_generation_stage", draft)
    result = await generate_personality_config_result("随意一点", target_language="Chinese", intent=intent)
    review = result.reference_dossier
    assert review is not None and review is not dossier
    assert review.model_inferences == ([] if description_only else ["Model guess."])
    assert any("偶尔停顿。" in text for text in review.adaptations)
    assert "Model guess." not in str(result.config.model_dump())
    assert "Unsupported material" not in str(review.profile_dimensions)
    assert not dossier.model_inferences and not dossier.adaptations
