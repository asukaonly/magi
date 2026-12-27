"""Real word support for optional shifts without reducing protective clamps."""

import pytest

from magi.personality.loader import PersonalityConfig, Register, SituationalShift
from magi.personality.turn_planner import PersonaTurnPlanner


def _config(when: str, attention: str = "") -> PersonalityConfig:
    persona = PersonalityConfig(
        registers={key: Register(behavior=key) for key in ("chat", "analysis", "task", "crisis")},
        situational_shifts=[SituationalShift(when=when, shift="Look at the detail.")],
    )
    persona.identity_core.attention_biases = [attention] if attention else []
    return persona


@pytest.mark.parametrize(("message", "condition"), [
    ("今天开会我提了个主意", "你随口提了个意外好笑的小细节"),
    ("那你觉得怎么样？", "突然问你觉得呢但没说什么事"),
    ("屋里有个人", "照片里有个人冲镜头招手"),
    ("吉他吉他吉他", "聊到吉他和排练"),
    ("I keep training", "rain"),
])
def test_fragments_or_repetition_do_not_count_twice(message: str, condition: str) -> None:
    plan = PersonaTurnPlanner().build_plan(config=_config(condition), user_message=message, scenario="chat", task_category="chat")
    assert not plan.active_shifts


@pytest.mark.parametrize(("message", "condition", "attention"), [
    ("我自己录吉他的时候弹得挺好", "聊到熟悉的吉他段落", "吉他声里哪一下没跟上拍子"),
    ("Going to the pottery studio", "Compare handmade pottery", "The glaze on pottery"),
    ("最近排练时吉他总是出错", "聊到吉他和排练", ""),
    ("下雨了吗", "下雨", ""),
])
def test_attention_can_support_one_word_and_otherwise_two_are_needed(
    message: str, condition: str, attention: str
) -> None:
    plan = PersonaTurnPlanner().build_plan(config=_config(condition, attention), user_message=message, scenario="chat", task_category="chat")
    assert [s.when for s in plan.active_shifts] == [condition]
    assert not plan.register_is_hard_clamp


@pytest.mark.parametrize("scenario", ["task", "analysis"])
def test_personal_interest_does_not_interrupt_focused_work(scenario: str) -> None:
    config = _config("聊到吉他和排练", "吉他")
    plan = PersonaTurnPlanner().build_plan(config=config, user_message="吉他排练", scenario=scenario, task_category=scenario)
    assert not plan.active_shifts


def test_two_selected_hints_never_hide_a_later_clamp() -> None:
    config = _config("下雨")
    config.situational_shifts.extend([
        SituationalShift("下雨", "Two"),
        SituationalShift("下雨", "Three"),
        SituationalShift("下雨时怕打雷", "Be gentle", serious_clamp=True),
    ])
    plan = PersonaTurnPlanner().build_plan(config=config, user_message="下雨时怕打雷", scenario="chat", task_category="chat")
    assert len(plan.active_shifts) == 2
    assert any(clamp.get("shift") == "Be gentle" for clamp in plan.quiet_hours)
