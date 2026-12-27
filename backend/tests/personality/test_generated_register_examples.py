"""Exercise generated examples from authoring through runtime selection."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from magi.api.routers.personality_config_schemas import PersonalityConfigModel
from magi.api.services.personality_generation import stage_pipeline
from magi.api.services.personality_generation.contracts import _GenerationRunContext
from magi.api.services.personality_generation.normalization import normalize_generated_personality_payload
from magi.api.services.personality_generation.pipeline import _build_personality_generation_result
from magi.personality.loader import PersonalityConfig
from magi.personality.register_examples import parse_register_example
from magi.personality.turn_planner import PersonaTurnPlanner


def _draft() -> dict[str, Any]:
    return {
        "name": "许砚",
        "identity_core": {
            "identity_statement": "习惯用同一件事比较不同做法。",
            "values_loved": ["具体的理由"],
            "values_rejected": ["口号"],
        },
        "idiolect": {"sentence_style": "简短。"},
        "registers": {
            "chat": {
                "behavior": "说清取舍。",
                "examples": [
                    "我会按超市分区排。比如两道菜都要用葱，走到蔬菜区一次就拿齐了。"
                    "要是出门前得逐道菜检查缺什么，按菜谱排更方便。",
                    "那我收回刚才说轻一点更方便的话。灯一直搁桌上，底座重一点反而稳，调灯头的时候不容易把整盏灯带歪。",
                ],
            },
            "analysis": {"examples": [
                "单看时间，不值得。半年手填一共半小时；做模板再核对六次，一共要七十二分钟。"
                "要是手填经常抄错，还得把返工的时间算进去。",
            ]},
            "task": {"examples": ["大家周五下午三点前把修改意见发群里就行。"]},
            "emotional": {"examples": ["早一点说不用了，也不至于白改一下午。你说吧，我听着。"]},
            "crisis": {"examples": []},
        },
    }


def test_missing_cues_do_not_create_fictitious_dialogue_or_block_generation() -> None:
    draft = _draft()
    assert sum(len(reg["examples"]) for reg in draft["registers"].values()) == 5
    result = _build_personality_generation_result(draft, [], target_language="Chinese")
    assert all(not reg.examples for reg in result.config.registers.values())
    assert result.config.registers["chat"].behavior == "说清取舍。"
    assert result.config.identity_core.identity_statement == draft["identity_core"]["identity_statement"]


def test_paired_examples_survive_and_are_selectable_only_from_their_user_cues() -> None:
    draft = _draft()
    original = "[User: 这个灯放哪？]\n许砚：桌边。\n记得给电线留点空。"
    draft["registers"]["chat"]["examples"].extend([
        original, "[用户：再加一页？] 许砚：先看谁会读。", r"[User: Dinner?]\nYes.",
        {"user_input": "带购物清单吗？", "assistant_reply": "带。"},
        {"assistant_reply": "没有前情。"}, "[User: ]\n缺少提问。", "[User: 只有提问。]\n",
    ])
    draft["bootstrap"] = {"opening_line": "你好。", "opening_examples": ["早。"]}
    source = deepcopy(draft)
    result = _build_personality_generation_result(draft, [], target_language="Chinese")
    assert draft == source
    assert result.config.bootstrap is not None and result.config.bootstrap.opening_examples == ["早。"]
    examples = result.config.registers["chat"].examples
    assert examples == [
        original, "[User: 再加一页？]\n许砚：先看谁会读。", "[User: Dinner?]\nYes.",
        "[User: 带购物清单吗？]\n带。",
    ]
    assert normalize_generated_personality_payload(result.config.model_dump())["registers"]["chat"]["examples"] == examples
    config = PersonalityConfig.from_dict(result.config.model_dump())
    for example in examples:
        parsed = parse_register_example(example)
        assert parsed
        plan = PersonaTurnPlanner().build_plan(
            config=config, scenario="chat", task_category="chat", user_message=parsed[0],
        )
        assert plan.selected_examples == [example]


@pytest.mark.asyncio
async def test_integration_never_receives_or_publishes_orphans(monkeypatch: pytest.MonkeyPatch) -> None:
    draft = _draft()
    valid = "[User: 真的有用吗？]\n看你拿它做什么。"
    draft["registers"]["chat"]["examples"].append(valid)
    current = PersonalityConfigModel(registers={"chat": {"examples": [valid]}})
    context = _GenerationRunContext(
        description="比较两种做法",
        target_language="Chinese",
        current_config=current,
        llm_override=None,
        intent=None,
        adapter_resolver=lambda *args, **kwargs: object(),
        adapter_factory=lambda *args, **kwargs: object(),
        stage_progress_callback=None,
    )
    calls: list[str] = []

    async def integrate(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs["prompt"])
        return {"registers": {"chat": {"examples": [valid, "别补写用户场景。"]}}}

    monkeypatch.setattr(stage_pipeline, "_run_generation_stage", integrate)
    await stage_pipeline._run_integration_personality_stage(context, [], draft, None)
    assert len(calls) == 1 and "按超市分区" not in calls[0] and "真的有用吗" in calls[0]
    assert draft["registers"]["chat"]["examples"] == [valid]
    assert current.registers["chat"].examples == [valid]
