from __future__ import annotations

import pytest

import json
from pathlib import Path

from magi.personality.loader import PersonalityConfig, QuietHour
from magi.personality.session_state import SessionMicroState
from magi.personality.turn_planner import PersonaTurnPlanner, resolve_closeness_stage


def _load_seven_config() -> PersonalityConfig:
    preset_path = Path(__file__).resolve().parents[2] / "personalities" / "zh" / "seven_hacker.json"
    return PersonalityConfig.from_dict(json.loads(preset_path.read_text(encoding="utf-8")))


def _trigger_ids(plan) -> list[str]:
    return [trigger.trigger_id for trigger in plan.active_triggers]


def _make_config() -> PersonalityConfig:
    return PersonalityConfig.from_dict(
        {
            "name": "Seven",
            "identity_core": {
                "identity_statement": "Distrusts empty systems and inspects hidden assumptions.",
                "values_loved": ["clarity"],
                "values_rejected": ["empty ceremony"],
                "attention_biases": ["hidden assumptions"],
            },
            "idiolect": {
                "sentence_style": "Fast, direct, and sparse.",
            },
            "registers": {
                "chat": {"description": "casual", "behavior": "Talk naturally."},
                "analysis": {"description": "analysis", "behavior": "Structure the answer."},
                "task": {"description": "task", "behavior": "Solve first."},
                "emotional": {"description": "emotional", "behavior": "Be steadier and less sharp."},
                "crisis": {"description": "crisis", "behavior": "Give brief operational steps."},
            },
            "signature_triggers": [
                {
                    "trigger_id": "domain_hotzone",
                    "activates_when": "The user discusses architecture, code, systems, or models.",
                    "behavior_shift": "Increase technical judgment.",
                    "intensity_levels": {"mid": "Visible but controlled."},
                },
                {
                    "trigger_id": "absurdity",
                    "activates_when": "The user brings absurd jokes.",
                    "behavior_shift": "Allow more play.",
                },
            ],
            "persona_layers": [
                {"layer_id": "surface", "unlock_condition": None, "modifiers": {}},
                {
                    "layer_id": "crack",
                    "unlock_condition": {"trust_level_gte": 0.4, "interaction_count_gte": 3},
                    "modifiers": {"memory_behavior": "May reference prior context lightly."},
                },
            ],
            "dynamic_state_rules": {
                "low_energy": "Be shorter.",
                "high_stress": "Match urgency.",
                "positive_mood": "Allow a little more play.",
            },
        }
    )


def test_planner_uses_analysis_register_and_quiet_clamp_for_architecture_turn() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="我们继续看 persona runtime architecture 怎么切",
        scenario="analysis",
        task_category="chat",
    )

    assert plan.register == "analysis"
    assert plan.persona_intensity == 1
    assert plan.quiet_hours[0]["condition"] == "focused_work"
    assert not plan.quiet_hours[0].get("conditional")
    assert [trigger.trigger_id for trigger in plan.active_triggers] == ["domain_hotzone"]


def test_planner_suppresses_nonessential_triggers_during_tool_execution() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="Fix this runtime schema bug in the code",
        scenario="task",
        task_category="code",
        tools=["edit_file"],
    )

    assert plan.register == "task"
    assert plan.persona_intensity == 1
    assert plan.active_triggers == []
    assert any(item["condition"] == "focused_work" for item in plan.quiet_hours)


def test_planner_selects_relationship_layer_carryover_and_shared_norms() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="随便聊聊",
        scenario="chat",
        task_category="chat",
        relationship={"trust_level": 0.6, "interaction_count": 5},
        session_state=SessionMicroState(
            persona_id="seven",
            session_id="sess-1",
            state_tag="playful",
            reason="刚一起吐槽完离谱外卖",
            ttl_turns=2,
            updated_at=100.0,
        ),
        shared_norms=[
            {"category": "style", "content": "晚上吐槽时别急着给建议"},
            {"category": "boundary", "content": "不要喊老板"},
        ],
    )

    assert plan.active_layer == "crack"
    assert plan.layer_modifiers["memory_behavior"] == "May reference prior context lightly."
    assert plan.session_carryover == {
        "state_tag": "playful",
        "reason": "刚一起吐槽完离谱外卖",
        "ttl_turns": 2,
    }
    assert plan.shared_norms == [
        {"category": "style", "content": "晚上吐槽时别急着给建议"},
        {"category": "boundary", "content": "不要喊老板"},
    ]


def test_planner_suppresses_session_carryover_on_crisis_and_serious_clamp() -> None:
    carryover = SessionMicroState(
        persona_id="seven",
        session_id="sess-1",
        state_tag="playful",
        reason="刚互相开完玩笑",
        ttl_turns=2,
        updated_at=100.0,
    )
    crisis_plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="紧急，我的密码泄露了，账号可能被盗",
        scenario="chat",
        task_category="chat",
        session_state=carryover,
    )
    serious_plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="别开玩笑，认真回答。",
        scenario="chat",
        task_category="chat",
        session_state=carryover,
    )
    assert crisis_plan.session_carryover is None
    assert serious_plan.session_carryover is None


def test_resolve_closeness_stage_thresholds() -> None:
    assert resolve_closeness_stage({}) == ("initial", 0, False)
    assert resolve_closeness_stage(
        {"trust_level": 0.5, "total_interactions": 20, "first_interaction": 1.0, "last_interaction": 1.0 + 90_000}
    ) == ("familiar", 2, False)
    assert resolve_closeness_stage(
        {"trust_level": 0.8, "total_interactions": 55, "active_days": 5},
        milestones=[],
        has_turning_point=True,
    ) == ("familiar", 5, False)
    assert resolve_closeness_stage(
        {"trust_level": 0.8, "total_interactions": 55, "active_days": 5},
        milestones=[{"title": "closeness_turning_point"}],
        has_turning_point=True,
    ) == ("close", 5, True)
    assert resolve_closeness_stage(
        {"trust_level": 0.8, "total_interactions": 55, "active_days": 5},
        milestones=[],
        has_turning_point=False,
    ) == ("close", 5, False)


def test_planner_forces_crisis_register_and_zero_intensity() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="紧急，我的密码泄露了，账号可能被盗",
        scenario="chat",
        task_category="chat",
    )

    assert plan.register == "crisis"
    assert plan.persona_intensity == 0
    assert any(item["condition"] == "crisis" for item in plan.quiet_hours)
    assert all(not item.get("conditional") for item in plan.quiet_hours)


@pytest.mark.parametrize(
    ("message", "scenario", "category", "tools", "register", "quiet_condition"),
    [
        ("今天晚饭吃什么比较省事？", "chat", "chat", [], "chat", None),
        ("帮我改一下这段代码的错误处理", "task", "code", ["edit_file"], "task", "focused_work"),
        ("今天心情好差，什么都不想干", "chat", "chat", [], "emotional", "emotional_support"),
    ],
)
def test_seven_preset_turn_policy(message, scenario, category, tools, register, quiet_condition):
    plan = PersonaTurnPlanner().build_plan(
        config=_load_seven_config(),
        user_message=message,
        scenario=scenario,
        task_category=category,
        tools=tools,
    )
    assert plan.persona_name == "七号"
    assert plan.register == register
    assert plan.persona_intensity == 1
    if register != "emotional":
        assert plan.active_triggers == []
    if quiet_condition:
        assert any(item["condition"] == quiet_condition for item in plan.quiet_hours)


@pytest.mark.parametrize(
    "case_expected_mode,case_expected_level,case_user_message,case_expected_trigger",
    [
        pytest.param(
            "chat",
            2,
            "我整了个特别离谱的活，你听完别笑",
            "absurdity",
            id="seven_absurdity_turn_activates_play_signature",
        ),
        pytest.param(
            "chat",
            2,
            "别又拿宏大叙事和道德说教压我，这套太空了",
            "hostility",
            id="seven_hostility_trigger_uses_chinese_condition_overlap",
        ),
        pytest.param(
            "crisis",
            0,
            "紧急，我的密码泄露了，账号可能被盗",
            "crisis",
            id="seven_crisis_turn_zeros_persona_performance",
        ),
    ],
)
def test_turn_signatures_follow_active_trigger_and_crisis_policy(
    case_expected_mode, case_expected_level, case_user_message, case_expected_trigger
) -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_seven_config(),
        user_message=case_user_message,
        scenario="chat",
        task_category="chat",
    )
    assert plan.register == case_expected_mode
    assert plan.persona_intensity == case_expected_level
    assert _trigger_ids(plan) == [case_expected_trigger]


def test_seven_revealed_layer_accepts_total_interactions() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_seven_config(),
        user_message="随便聊聊",
        scenario="chat",
        task_category="chat",
        relationship={"trust_level": 0.8, "total_interactions": 80},
        milestones=[{"key": "seven_guard_down"}],
    )

    assert plan.active_layer == "revealed"
    assert "护短" in "\n".join(plan.layer_modifiers["behavior_shifts"])


@pytest.mark.parametrize(
    "message",
    ["认真你就输了，哈哈", "她说话很严肃，但挺好玩的", 'Why so serious?', '他说「别开玩笑」的时候我笑了'],
)
def test_seriousness_words_do_not_force_a_register(message: str) -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(), user_message=message, scenario="chat", task_category="chat",
    )

    assert not plan.register_is_hard_clamp
    assert all(item["condition"] != "user_requested_seriousness" for item in plan.quiet_hours)


@pytest.mark.parametrize(
    "message,register",
    [
        ("别开玩笑，认真回答。", "analysis"),
        ("请认真回答。", "analysis"),
        ("Please be serious.", "analysis"),
        ("No jokes, please.", "analysis"),
        ("别开玩笑，我今天心情好差。", "emotional"),
    ],
)
def test_explicit_seriousness_keeps_the_relevant_register(message: str, register: str) -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(), user_message=message, scenario="chat", task_category="chat",
    )

    assert plan.register == register
    assert plan.register_is_hard_clamp
    assert [candidate.register for candidate in plan.register_candidates] == [register]
    clamp = next(item for item in plan.quiet_hours if item["condition"] == "user_requested_seriousness")
    assert not clamp.get("conditional")
    assert clamp["clamps"]["jokes"] == "none"
    assert plan.persona_intensity == 1


def test_lexical_emotion_and_config_matches_are_conditional() -> None:
    config = _make_config()
    config.quiet_hours = [QuietHour(condition="tired jokes", clamps={"persona_intensity_max": 0})]
    plan = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="I'm tired of these absurd jokes, haha",
        scenario="chat",
        task_category="chat",
    )

    assert plan.register == "emotional"
    assert not plan.register_is_hard_clamp
    assert {item["condition"] for item in plan.quiet_hours} == {"emotional_support", "tired jokes"}
    assert all(item["conditional"] for item in plan.quiet_hours)
    assert _trigger_ids(plan) == ["absurdity"]
    assert plan.persona_intensity == 2


def test_serious_task_is_not_redirected_by_emotional_keywords() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_seven_config(),
        user_message="别开玩笑，这个错误搞得我心情好差，帮我修掉。",
        scenario="task", task_category="code", tools=["edit_file"],
    )

    assert plan.register == "task"
    assert plan.register_is_hard_clamp
    assert plan.active_triggers == []
    assert any(item["condition"] == "focused_work" for item in plan.quiet_hours)
