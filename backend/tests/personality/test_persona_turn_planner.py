from __future__ import annotations

import json
from pathlib import Path

import pytest

from magi.personality.loader import PersonalityConfig, SituationalShift
from magi.personality.session_state import SessionMicroState
from magi.personality.turn_planner import PersonaTurnPlanner, resolve_closeness_stage


def _load_qihao_config() -> PersonalityConfig:
    preset_path = Path(__file__).resolve().parents[2] / "personalities" / "zh" / "qihao.json"
    return PersonalityConfig.from_dict(json.loads(preset_path.read_text(encoding="utf-8")))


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
            "situational_shifts": [
                {
                    "when": "The user discusses architecture, code, systems, or models.",
                    "shift": "Increase technical judgment.",
                    "serious_clamp": False,
                },
                {
                    "when": "The user brings absurd jokes.",
                    "shift": "Allow more play.",
                    "serious_clamp": False,
                },
            ],
            "closeness_growth": {
                "familiar": "May reference prior context lightly.",
                "close": "Candid and quietly protective.",
                "turning_point": "Honest disagreement resolved with mutual respect.",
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
    assert not plan.active_shifts
    assert [candidate.register for candidate in plan.register_candidates] == ["analysis"]


def test_planner_suppresses_nonessential_shifts_during_tool_execution() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="Fix this runtime schema bug in the code",
        scenario="task",
        task_category="code",
        tools=["edit_file"],
    )

    assert plan.register == "task"
    assert plan.persona_intensity == 1
    assert plan.active_shifts == []
    assert any(item["condition"] == "focused_work" for item in plan.quiet_hours)


def test_planner_selects_closeness_carryover_and_shared_norms() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="随便聊聊",
        scenario="chat",
        task_category="chat",
        relationship={"trust_level": 0.6, "total_interactions": 35, "active_days": 3},
        session_state=SessionMicroState(
            persona_id="qihao",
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

    assert plan.closeness_stage == "familiar"
    assert plan.closeness_guidance == "May reference prior context lightly."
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
        persona_id="qihao",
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
def test_qihao_preset_turn_policy(message, scenario, category, tools, register, quiet_condition):
    plan = PersonaTurnPlanner().build_plan(
        config=_load_qihao_config(),
        user_message=message,
        scenario=scenario,
        task_category=category,
        tools=tools,
    )
    assert plan.persona_name == "七号"
    assert plan.register == register
    assert plan.persona_intensity == 1
    if register != "emotional":
        assert plan.active_shifts == []
    if quiet_condition:
        assert any(item["condition"] == quiet_condition for item in plan.quiet_hours)


@pytest.mark.parametrize("message", [
    "我整了个特别离谱的活，你听完别笑",
    "别又拿宏大叙事和道德说教压我，这套太空了",
])
def test_qihao_does_not_need_a_play_or_hostility_script(message: str) -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_qihao_config(), user_message=message, scenario="chat", task_category="chat",
    )
    assert plan.register == "chat"
    assert plan.persona_intensity == 1
    assert not plan.active_shifts
    assert not plan.selected_examples


def test_qihao_crisis_still_suppresses_performance() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_qihao_config(), user_message="紧急，我的密码泄露了，账号可能被盗",
        scenario="chat", task_category="chat",
    )
    assert plan.register == "crisis"
    assert plan.persona_intensity == 0
    assert any("止损步骤" in str(item.get("shift")) for item in plan.quiet_hours)


def test_qihao_close_stage_accepts_total_interactions_and_turning_point() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_qihao_config(),
        user_message="随便聊聊",
        scenario="chat",
        task_category="chat",
        relationship={"trust_level": 0.8, "total_interactions": 80, "active_days": 5},
        milestones=[{"key": "closeness_turning_point"}],
    )

    assert plan.closeness_stage == "close"
    assert "说在乎时用不着再拐个弯" in plan.closeness_guidance


@pytest.mark.parametrize(
    "message",
    ["认真你就输了，哈哈", "她说话很严肃，但挺好玩的", "Why so serious?", "他说「别开玩笑」的时候我笑了"],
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


def test_lexical_emotion_and_config_serious_clamps_are_conditional() -> None:
    config = _make_config()
    config.situational_shifts.append(
        SituationalShift(
            when="tired jokes",
            shift="Drop jokes if the user is genuinely exhausted.",
            serious_clamp=True,
        )
    )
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
    assert [shift.shift for shift in plan.active_shifts] == ["Allow more play."]
    assert plan.persona_intensity == 1


def test_serious_task_is_not_redirected_by_emotional_keywords() -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_load_qihao_config(),
        user_message="别开玩笑，这个错误搞得我心情好差，帮我修掉。",
        scenario="task", task_category="code", tools=["edit_file"],
    )

    assert plan.register == "task"
    assert plan.register_is_hard_clamp
    assert plan.active_shifts == []
    assert any(item["condition"] == "focused_work" for item in plan.quiet_hours)


def test_custom_serious_clamp_and_tool_tasks_suppress_playful_carryover() -> None:
    config = _make_config()
    config.situational_shifts.append(
        SituationalShift(
            when="面试结束时",
            shift="先听完，别打趣。",
            serious_clamp=True,
        )
    )
    playful = SessionMicroState(
        persona_id="qihao",
        session_id="sess-1",
        state_tag="playful",
        reason="刚才互相开玩笑",
        ttl_turns=2,
        updated_at=100.0,
    )
    focused = SessionMicroState(
        persona_id="qihao",
        session_id="sess-1",
        state_tag="focused",
        reason="正在一起核对数据",
        ttl_turns=2,
        updated_at=100.0,
    )

    interview_plan = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="面试结束",
        scenario="chat",
        task_category="chat",
        session_state=playful,
    )
    assert any("先听完，别打趣" in str(item.get("shift") or "") for item in interview_plan.quiet_hours)
    assert interview_plan.session_carryover is None

    tool_playful_plan = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="帮我核对这个 CSV 的列数",
        scenario="chat",
        task_category="chat",
        tools=["file_read"],
        session_state=playful,
    )
    assert tool_playful_plan.session_carryover is None

    tool_focused_plan = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="帮我核对这个 CSV 的列数",
        scenario="chat",
        task_category="chat",
        tools=["file_read"],
        session_state=focused,
    )
    assert tool_focused_plan.session_carryover == {"state_tag": "focused", "ttl_turns": 2}


def test_cryptography_discussion_does_not_trigger_crisis_clamp() -> None:
    zh_plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="聊聊密码学的历史",
        scenario="chat",
        task_category="chat",
    )
    en_plan = PersonaTurnPlanner().build_plan(
        config=_make_config(),
        user_message="How does password hashing work in modern auth?",
        scenario="chat",
        task_category="chat",
    )
    assert zh_plan.register != "crisis"
    assert not zh_plan.register_is_hard_clamp
    assert en_plan.register != "crisis"
    assert not en_plan.register_is_hard_clamp


def test_short_custom_conditions_match_exact_and_substring_turns() -> None:
    config = _make_config()
    config.situational_shifts.extend(
        [
            SituationalShift(when="下雨", shift="语气温和一点，顺口提一句天气。"),
            SituationalShift(when="rain", shift="Keep tone quiet and cozy."),
        ]
    )

    exact_zh = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="下雨",
        scenario="chat",
        task_category="chat",
    )
    assert any(s.when == "下雨" for s in exact_zh.active_shifts)

    sentence_zh = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="外面突然下雨了",
        scenario="chat",
        task_category="chat",
    )
    assert any(s.when == "下雨" for s in sentence_zh.active_shifts)

    en_match = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="It started to rain outside.",
        scenario="chat",
        task_category="chat",
    )
    assert any(s.when == "rain" for s in en_match.active_shifts)

    en_non_match = PersonaTurnPlanner().build_plan(
        config=config,
        user_message="Let's train the model tonight.",
        scenario="chat",
        task_category="chat",
    )
    assert all(s.when != "rain" for s in en_non_match.active_shifts)



@pytest.mark.parametrize(("message", "incident"), [
    ("Explain Java memory leaks", False),
    ("我发现我的程序发生了内存泄露", False),
    ("My Java application leaked memory", False),
    ("My password was not leaked", False),
    ("请问如果我的账号被盗该怎么办？", False),
    ("I accidentally posted my production API key in a public chat", True),
    ("解释一下数据泄露和内存泄露的区别", False),
    ("What is a data leak?", False),
    ("我刚把凭据发到公开群了", True),
    ("My password was stolen. What should I do?", True),
    ("We just discovered a data breach", True),
    ("What if my password was stolen?", False),
])
def test_reported_incidents_are_distinct_from_discussion(message, incident):
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(), user_message=message, scenario="chat", task_category="chat",
    )
    assert (plan.register == "crisis" and plan.register_is_hard_clamp) is incident


@pytest.mark.parametrize("tag", ["playful", "guarded", "gentle", "focused", "engaged"])
def test_focused_work_never_inherits_previous_topic(tag):
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(), user_message="Count the rows", scenario="task", task_category="task",
        tools=["file_read"], session_state={"state_tag": tag, "reason": "old topic", "ttl_turns": 2},
    )
    expected = {"state_tag": "focused", "ttl_turns": 2} if tag == "focused" else None
    assert plan.session_carryover == expected

@pytest.mark.parametrize("message", ["今天好累", "累死了", "我今天心情不好", "我很累", "累"])
def test_emotional_cue_does_not_infer_hostility(message: str) -> None:
    config = _make_config()
    config.situational_shifts = [
        SituationalShift(when="用户情绪化攻击或指出司辰的判断有问题时", shift="先自查再划界")
    ]
    plan = PersonaTurnPlanner().build_plan(
        config=config, user_message=message, scenario="chat", task_category="chat",
    )
    assert {c.register for c in plan.register_candidates} == {"emotional", "chat"}
    assert not plan.active_shifts


@pytest.mark.parametrize("message", ["I collect memory cards.", "我买了个模型", "I feel unsatisfied.", "我上次累计提交了多少？", "经验积累了很多"])
def test_topic_words_alone_do_not_choose_a_task_or_emotion(message: str) -> None:
    plan = PersonaTurnPlanner().build_plan(
        config=_make_config(), user_message=message, scenario="chat", task_category="chat",
    )
    assert [c.register for c in plan.register_candidates] == ["chat"]
    assert not plan.active_shifts and not plan.quiet_hours


@pytest.mark.parametrize("message", ["别开玩笑，今天下雨", "紧急，今天下雨"])
def test_seriousness_overrides_even_an_exact_playful_match(message: str) -> None:
    config = _make_config()
    config.situational_shifts = [SituationalShift(when="下雨", shift="讲个笑话")]
    plan = PersonaTurnPlanner().build_plan(
        config=config, user_message=message, scenario="chat", task_category="chat",
    )
    assert plan.register_is_hard_clamp
    assert not plan.active_shifts


def test_conditional_suggestions_keep_their_scope_and_do_not_raise_intensity() -> None:
    from magi.context.renderer import PromptContextRenderer

    config = _make_config()
    config.situational_shifts = [SituationalShift(when="谈到大雨", shift="可以接着开玩笑")]
    plan = PersonaTurnPlanner().build_plan(
        config=config, user_message="他刚谈到大雨", scenario="chat", task_category="chat",
    )
    steer = "\n".join(PromptContextRenderer()._render_persona_turn_steer(plan, cjk=True))
    assert "仅在符合「谈到大雨」时参考：可以接着开玩笑" in steer
    assert plan.persona_intensity == 1
    assert plan.situation_strength == "ordinary"
