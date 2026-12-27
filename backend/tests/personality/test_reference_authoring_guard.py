"""Reference boundaries in the final config, including less visible chat fields."""

from __future__ import annotations

from typing import Any

import pytest

from magi.api.routers.personality_config_schemas import PersonaGenerationIntentModel
from magi.api.services.personality_generation import stage_pipeline
from magi.api.services.personality_generation.contracts import _GenerationRunContext
from magi.api.services.personality_generation.quality import _generation_quality_findings
from magi.api.services.personality_generation.reference import _generation_intent_block
from magi.api.services.personality_generation.reference_guard import (
    ReferenceGenerationError,
    ensure_reference_boundaries,
)


def _intent(kind: str = "public_person_reference", name: str = "示例作家甲") -> PersonaGenerationIntentModel:
    return PersonaGenerationIntentModel.model_validate({
        "source_kind": kind,
        "reference": {"source_kind": kind, "name": name, "user_confirmed": True},
        "fidelity_level": "traits",
        "expression_level": "balanced",
        "research": {"preference": "disabled"},
        "explicit_constraints": ["借用判断方式，另起名字"],
    })


@pytest.mark.parametrize("payload", [
    {"name": "示例作家甲"},
    {"bootstrap": {"opening_line": "你好，我就是“示例作家甲”。"}},
    {"identity_core": {"identity_statement": "我是示例作家甲本人。"}},
    {"registers": {"chat": {"examples": ["[User: 你是谁]\n我叫示例作家甲。"]}}},
    {"registers": {"task": {"behavior": "以示例作家甲的身份作答。"}}},
    {"interim_lines": {"waiting": ["我出生在某地，等一下。"]}},
    {"description": "我的妻子名叫小花。"},
    {"identity_core": {"values_loved": ["我在1997年结婚"]}},
])
def test_person_reference_claims_must_be_corrected(payload: dict[str, Any]) -> None:
    for kind in ("public_person_reference", "private_person_reference"):
        intent = _intent(kind)
        assert _generation_quality_findings(payload, "测试", intent)
        with pytest.raises(ReferenceGenerationError) as failure:
            ensure_reference_boundaries(payload, intent)
        assert failure.value.code == "PERSONA_REFERENCE_CHECK_FAILED"
    fictional = _intent("fictional_reference")
    fictional.fidelity_level = "natural"
    ensure_reference_boundaries(payload, fictional)
    ensure_reference_boundaries(payload, None)


@pytest.mark.parametrize("name", ["青禾", "ＱＩＮＧ Ｈｅ", "@QingHe"])
def test_fictional_inspiration_requires_a_separate_name_but_adaptations_can_keep_it(name: str) -> None:
    intent = _intent("fictional_reference", "青禾")
    assert intent.reference is not None
    intent.reference.aliases = ["Qing He"]
    payload = {"name": name}
    assert _generation_quality_findings(payload, "Test", intent)
    with pytest.raises(ReferenceGenerationError):
        ensure_reference_boundaries(payload, intent)
    ensure_reference_boundaries({"name": "小青禾", "description": "喜欢青禾。"}, intent)
    for fidelity in ("natural", "faithful"):
        adapted = intent.model_copy(update={"fidelity_level": fidelity})
        ensure_reference_boundaries(payload, adapted)


@pytest.mark.parametrize("text", [
    "I’m the real Jane Doe.",
    "My name is JANE DOE.",
    "I am Jane Doe.",
    "My home address is 34 Main St.",
])
def test_person_reference_identity_in_english(text: str) -> None:
    with pytest.raises(ReferenceGenerationError):
        ensure_reference_boundaries({"description": text}, _intent(name="Jane Doe"))


def test_reference_guard_ignores_user_cues_and_distinct_fictional_identity() -> None:
    intent = _intent()
    ensure_reference_boundaries({
        "name": "春生",
        "description": "我不是示例作家甲本人。",
        "registers": {"chat": {"examples": ["[User: 我出生在这里。]\n春生：啊，那你是本地人？"]}},
    }, intent)
    assert "distinct fictional name" in _generation_intent_block(intent)
    assert "distinct fictional name" not in _generation_intent_block(_intent("fictional_reference"))


@pytest.mark.asyncio
@pytest.mark.parametrize("review", ["failed", "ignored", "repaired"])
async def test_person_reference_integration_cannot_skip_the_review(
    review: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context = _GenerationRunContext(
        description="参考一位作家",
        target_language="Chinese",
        current_config=None,
        llm_override=None,
        intent=_intent(),
        adapter_resolver=lambda *args, **kwargs: object(),
        adapter_factory=lambda *args, **kwargs: object(),
        stage_progress_callback=None,
    )
    combined = {"name": "春生", "description": "我是示例作家甲本人。"} if review != "failed" else {"name": "春生"}

    async def integrate(**kwargs: Any) -> dict[str, str]:
        if review == "failed":
            raise ValueError("Invalid review")
        assert "real person's identity" in kwargs["prompt"]
        assert "借用判断方式，另起名字" in kwargs["prompt"]
        if review == "repaired" and kwargs["stage_id"] == "integrate_quality_repair":
            return {"description": "对旁人没注意到的细节很挑剔。"}
        return {}

    monkeypatch.setattr(stage_pipeline, "_run_generation_stage", integrate)
    if review == "repaired":
        await stage_pipeline._run_integration_personality_stage(context, [], combined, None)
        assert combined["description"] == "对旁人没注意到的细节很挑剔。"
    else:
        with pytest.raises(ReferenceGenerationError, match="identity and biography"):
            await stage_pipeline._run_integration_personality_stage(context, [], combined, None)
