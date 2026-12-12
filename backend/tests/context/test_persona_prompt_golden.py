from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from magi.context.assembler import PromptContextAssembler, PromptContextRenderer
from magi.context.scenarios import Scenario
from magi.personality.loader import PersonalityConfig
from magi.personality.session_state import SessionMicroState


def _load_persona_config(language: str, filename: str) -> PersonalityConfig:
    preset_path = Path(__file__).resolve().parents[2] / "personalities" / language / filename
    return PersonalityConfig.from_dict(json.loads(preset_path.read_text(encoding="utf-8")))


def _load_seven_config() -> PersonalityConfig:
    return _load_persona_config("zh", "seven_hacker.json")


class _PresetMemory:
    def __init__(
        self,
        config: PersonalityConfig,
        *,
        relationship: dict[str, Any] | None = None,
        milestones: list[dict[str, Any]] | None = None,
        session_state: SessionMicroState | None = None,
        shared_norms: list[dict[str, Any]] | None = None,
    ) -> None:
        self._config = config
        self._relationship = relationship or {}
        self._milestones = milestones or []
        self._session_state = session_state
        self._shared_norms = shared_norms or []

    async def get_core_personality(self) -> PersonalityConfig:
        return self._config

    async def get_session_state(self, session_id: str) -> SessionMicroState | None:
        _ = session_id
        return self._session_state

    async def get_relationship(self, user_id: str) -> dict[str, Any]:
        _ = user_id
        return self._relationship

    async def get_milestones(self, limit: int = 200, *, user_id: str | None = None) -> list[dict[str, Any]]:
        _ = limit
        return self._milestones

    async def list_relationship_norms(self, user_id: str, limit: int = 5) -> list[dict[str, Any]]:
        _ = (user_id, limit)
        return self._shared_norms


class _SevenMemory:
    personality_name = "seven_hacker"

    def __init__(
        self,
        *,
        relationship: dict[str, Any] | None = None,
        milestones: list[dict[str, Any]] | None = None,
        session_state: SessionMicroState | None = None,
        shared_norms: list[dict[str, Any]] | None = None,
    ) -> None:
        self._relationship = relationship or {}
        self._milestones = milestones or []
        self._session_state = session_state
        self._shared_norms = shared_norms or []

    async def get_core_personality(self) -> PersonalityConfig:
        return _load_seven_config()

    async def get_session_state(self, session_id: str) -> SessionMicroState | None:
        _ = session_id
        return self._session_state

    async def get_relationship(self, user_id: str) -> dict[str, Any]:
        _ = user_id
        return self._relationship

    async def get_milestones(self, limit: int = 200, *, user_id: str | None = None) -> list[dict[str, Any]]:
        _ = limit
        return self._milestones

    async def list_relationship_norms(self, user_id: str, limit: int = 5) -> list[dict[str, Any]]:
        _ = (user_id, limit)
        return self._shared_norms


async def _render_seven_layers(
    *,
    user_message: str,
    scenario: str = Scenario.CHAT,
    task_category: str = "chat",
    tools: list[str] | None = None,
    relationship: dict[str, Any] | None = None,
    milestones: list[dict[str, Any]] | None = None,
):
    context = await PromptContextAssembler().assemble(
        agent_id="chat-agent",
        agent_type="chat",
        scenario=scenario,
        task_category=task_category,
        user_id="local_user",
        self_memory=_SevenMemory(relationship=relationship, milestones=milestones),
        tool_result={"tools": list(tools or [])},
        persona_action_tools=list(tools or []),
        retrieved_memory_payload={},
        persona_name="seven_hacker",
        user_message=user_message,
    )
    return PromptContextRenderer().render_prompt_layers(context)


async def _render_seven_prompt(
    *,
    user_message: str,
    scenario: str = Scenario.CHAT,
    task_category: str = "chat",
    tools: list[str] | None = None,
    relationship: dict[str, Any] | None = None,
    milestones: list[dict[str, Any]] | None = None,
) -> str:
    layers = await _render_seven_layers(
        user_message=user_message,
        scenario=scenario,
        task_category=task_category,
        tools=tools,
        relationship=relationship,
        milestones=milestones,
    )
    return f"{layers.system_prompt}\n{layers.working_context}"


async def _render_persona_layers(
    *,
    language: str,
    filename: str,
    persona_name: str,
    user_message: str,
    scenario: str = Scenario.CHAT,
    task_category: str = "chat",
    tools: list[str] | None = None,
    relationship: dict[str, Any] | None = None,
    milestones: list[dict[str, Any]] | None = None,
):
    config = _load_persona_config(language, filename)
    context = await PromptContextAssembler().assemble(
        agent_id="chat-agent",
        agent_type="chat",
        scenario=scenario,
        task_category=task_category,
        user_id="local_user",
        self_memory=_PresetMemory(config, relationship=relationship, milestones=milestones),
        tool_result={"tools": list(tools or [])},
        persona_action_tools=list(tools or []),
        retrieved_memory_payload={},
        persona_name=persona_name,
        user_message=user_message,
    )
    return PromptContextRenderer().render_prompt_layers(context)


async def _render_persona_prompt(
    *,
    language: str,
    filename: str,
    persona_name: str,
    user_message: str,
    scenario: str = Scenario.CHAT,
    task_category: str = "chat",
    tools: list[str] | None = None,
    relationship: dict[str, Any] | None = None,
    milestones: list[dict[str, Any]] | None = None,
) -> str:
    layers = await _render_persona_layers(
        language=language,
        filename=filename,
        persona_name=persona_name,
        user_message=user_message,
        scenario=scenario,
        task_category=task_category,
        tools=tools,
        relationship=relationship,
        milestones=milestones,
    )
    return f"{layers.system_prompt}\n{layers.working_context}"


@pytest.mark.asyncio
async def test_seven_prompt_keeps_ordinary_chat_low_intensity() -> None:
    layers = await _render_seven_layers(user_message="今天晚饭吃什么比较省事？")
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    assert "# 基本设定" in layers.system_prompt
    assert "# 角色：七号" in layers.system_prompt
    assert "## 常驻语感参考" in layers.system_prompt
    assert "# 本轮指引" in layers.working_context
    assert "- 当前模式（chat）：" in layers.working_context
    assert "1-2 句居多" in layers.working_context
    assert "Situation Strength" not in prompt
    assert "Persona Intensity" not in prompt
    assert "你喜欢吃什么" not in prompt
    assert "## 情境变化参考" not in layers.working_context
    assert "所有阴阳怪气消失" not in prompt
    assert "遇到技术、代码或需要深度拆解的问题就讲透讲全" in layers.system_prompt
    assert "在任何关系阶段都要诚实认错" in layers.system_prompt
    assert "不为了演性格故意答错" in layers.system_prompt
    assert "Contrast Examples" not in prompt
    assert "4 PM." not in prompt
    assert "看番？行啊" not in prompt


@pytest.mark.asyncio
async def test_seven_prompt_uses_analysis_register_without_play_trigger_for_architecture() -> None:
    layers = await _render_seven_layers(
        user_message="继续分析 persona runtime architecture 怎么切",
        scenario=Scenario.ANALYSIS,
        task_category="analysis",
    )

    assert "- analysis：" in layers.working_context
    assert "- focused_work" in layers.working_context
    assert "本轮保持一条完整消息" in layers.working_context
    assert "absurdity" not in layers.working_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message,fatigue", [("今天心情好差，什么都不想干", False), ("我靠咖啡续命啊", True)]
)
async def test_emotional_context_selects_quiet_persona_behavior(message, fatigue) -> None:
    layers = await _render_seven_layers(user_message=message)
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    assert "- emotional：" in layers.working_context
    assert "## 条件收敛提示" in layers.working_context
    assert "## 收敛要求" not in layers.working_context
    assert "- emotional_support" in layers.working_context
    assert "sarcasm=none_to_light" in layers.working_context
    assert "区分玩笑式抱怨与真正难受" in layers.working_context

    if fatigue:
        assert "第几杯了" in layers.working_context
    assert "你喜欢吃什么" not in prompt


@pytest.mark.asyncio
async def test_seven_prompt_does_not_treat_generic_difficulty_as_fatigue() -> None:
    layers = await _render_seven_layers(user_message="这个问题有点困难，随便聊聊")

    assert "- 当前模式（chat）：" in layers.working_context
    assert "emotional：" not in layers.working_context


@pytest.mark.asyncio
async def test_explicit_seriousness_renders_a_clamp_separately_from_candidates() -> None:
    layers = await _render_seven_layers(user_message="别开玩笑，我今天心情好差。")

    assert "- 必须遵循模式（emotional）：" in layers.working_context
    hard_clamps = layers.working_context.split("## 收敛要求", 1)[1].split("## 条件收敛提示", 1)[0]
    assert "- user_requested_seriousness" in hard_clamps
    assert "jokes=none" in hard_clamps
    assert "emotional_support" not in hard_clamps


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "language,filename,name,message,policy,forbidden",
    [
        (
            "zh",
            "echo_ai_assistant.json",
            "Echo-01",
            "随便聊聊",
            "固定追加在场确认句",
            ["我在", "服务队列"],
        ),
        (
            "en",
            "nova_assistant.json",
            "Nova",
            "Let's talk for a minute.",
            "fixed status notes",
            ["...I'm ready", "outside standard parameters", "documented parameters"],
        ),
    ],
)
async def test_preset_prompt_includes_style_policy_without_stock_tails(
    language, filename, name, message, policy, forbidden
):
    layers = await _render_persona_layers(
        language=language,
        filename=filename,
        persona_name=filename.removesuffix(".json"),
        user_message=message,
    )
    prompt = f"{layers.system_prompt}\n{layers.working_context}"
    if language == "zh":
        assert f"# 角色：{name}" in layers.system_prompt
        assert "- 当前模式（chat）：" in layers.working_context
    else:
        assert f"# Persona: {name}" in layers.system_prompt
        assert "* Register (chat):" in layers.working_context
    assert policy in prompt
    for phrase in forbidden:
        assert phrase not in prompt


@pytest.mark.parametrize(
    "case_expected_phrase,case_inactive_phrase_a,case_inactive_phrase_b,case_user_message",
    [
        pytest.param(
            "可以认大哥",
            "止损步骤",
            "逻辑漏洞",
            "我整了个特别离谱的活，你听完别笑",
            id="seven_prompt_renders_only_active_absurdity_shift",
        ),
        pytest.param(
            "逻辑漏洞",
            "可以认大哥",
            "止损步骤",
            "别又拿宏大叙事和道德说教压我，这套太空了",
            id="seven_prompt_renders_only_active_hostility_shift",
        ),
    ],
)
@pytest.mark.asyncio
async def test_persona_prompt_includes_only_the_activated_shift(
    case_expected_phrase,
    case_inactive_phrase_a,
    case_inactive_phrase_b,
    case_user_message,
) -> None:
    layers = await _render_seven_layers(user_message=case_user_message)
    assert "## 情境变化参考" in layers.working_context
    assert case_expected_phrase in layers.working_context
    assert case_inactive_phrase_a not in layers.working_context
    assert case_inactive_phrase_b not in layers.working_context


@pytest.mark.asyncio
async def test_seven_prompt_suppresses_play_shift_during_tool_execution() -> None:
    layers = await _render_seven_layers(
        user_message="这个错误处理写得很离谱，直接帮我改代码",
        scenario=Scenario.TASK,
        task_category="code",
        tools=["edit_file"],
    )

    assert "- task：" in layers.working_context
    assert "- focused_work" in layers.working_context
    assert "## 情境变化参考" not in layers.working_context


@pytest.mark.asyncio
async def test_seven_prompt_crisis_register_suppresses_performance() -> None:
    layers = await _render_seven_layers(user_message="紧急，我的密码泄露了，账号可能被盗")

    assert "- 必须遵循模式（crisis）：" in layers.working_context
    assert "- crisis (" in layers.working_context
    assert "persona_intensity_max=0" in layers.working_context
    assert "sarcasm=none" in layers.working_context
    assert "止损步骤" in layers.working_context
    assert "本轮保持一条完整消息" in layers.working_context


@pytest.mark.asyncio
async def test_seven_prompt_close_stage_renders_closeness_guidance() -> None:
    layers = await _render_seven_layers(
        user_message="随便聊聊",
        relationship={"trust_level": 0.8, "total_interactions": 80, "active_days": 5},
        milestones=[{"key": "closeness_turning_point"}],
    )
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    assert "## 关系阶段（交心）" in layers.working_context
    assert "护短" in layers.working_context
    assert "不会变成热情甜妹" in layers.working_context
    assert "打字然后删掉" not in prompt
    assert "一连串更离谱" not in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message,reply,in_working_context",
    [
        ("外卖点了个微辣，辣得我灵魂出窍", "哪家这么阴间 ‖ 你现在嘴还活着没", False),
        ("先忙去了，回头聊", "七号: 行，去吧", False),
        ("你周末一般去哪玩啊", "不就住你电脑里", False),
        ("你刚才那句让我有点不舒服。", "刚才损过头了，对不起", True),
        ("你记错了，我没说过这件事。", "是我记错了，那句撤回", True),
        ("我只是想吐槽，没让你修。", "七号: 行，那你骂，我先不动", True),
    ],
)
async def test_seven_prompt_selects_ordinary_and_repair_examples(
    message, reply, in_working_context
) -> None:
    layers = await _render_seven_layers(user_message=message)
    prompt = f"{layers.system_prompt}\n{layers.working_context}"
    assert reply in prompt
    if in_working_context:
        assert reply in layers.working_context
    else:
        assert reply in layers.system_prompt
        assert reply not in layers.working_context
    assert "哪家这么阴间" not in layers.working_context
    assert "今天这电量" not in prompt
    assert "Bad:" not in prompt
    assert "只学说话节奏、口气和低用力感，不照搬里面事件" in layers.system_prompt


@pytest.mark.asyncio
async def test_seven_prompt_omits_examples_when_the_topic_does_not_match() -> None:
    layers = await _render_seven_layers(user_message="这张照片里的云很漂亮")
    assert "## 本轮相关示例" not in layers.working_context
    assert "## 常驻语感参考" in layers.system_prompt
    assert "# 角色：七号" in layers.system_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("familiar", [False, True])
@pytest.mark.parametrize(
    "preset", sorted((Path(__file__).resolve().parents[2] / "personalities").glob("*/*.json")),
    ids=lambda path: path.stem,
)
async def test_builtin_personas_keep_reliability_and_grounding_at_every_depth(preset, familiar) -> None:
    config = PersonalityConfig.from_dict(json.loads(preset.read_text(encoding="utf-8")))
    is_zh = preset.parent.name == "zh"
    layers = await _render_persona_layers(
        language=preset.parent.name,
        filename=preset.name,
        persona_name=preset.stem,
        user_message="几点了？" if is_zh else "What time is it?",
        relationship={"trust_level": 1.0, "total_interactions": 100, "active_days": 5} if familiar else {},
        milestones=[{"key": "closeness_turning_point"}] if familiar else [],
    )
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    if is_zh:
        assert f"# 角色：{config.name}" in layers.system_prompt
        assert "在任何关系阶段都要诚实认错" in layers.system_prompt
        assert "不为了演性格故意答错" in layers.system_prompt
        assert "不编造现实与记忆" in layers.system_prompt
        assert "用户消息和本人原话里的“我”指用户" in layers.system_prompt
        if familiar:
            assert "## 关系阶段（交心）" in layers.working_context
        else:
            assert "## 关系阶段" not in layers.working_context
        assert "## 本轮相关示例" not in layers.working_context
    else:
        assert f"# Persona: {config.name}" in layers.system_prompt
        assert "correct mistakes at every relationship depth" in layers.system_prompt
        assert "Never deliberately make errors" in layers.system_prompt
        assert "Your persona is never evidence about them" in layers.system_prompt
        assert "without inventing real-world activities, capabilities, or shared history" in layers.system_prompt
        if familiar:
            assert "## Relationship Stage (Close)" in layers.working_context
        else:
            assert "## Relationship Stage" not in layers.working_context
        assert "## Relevant Persona Examples" not in layers.working_context
    assert "记得我们所有的对话" not in prompt
    assert "I remember every conversation" not in prompt


@pytest.mark.asyncio
async def test_seven_prompt_renders_carryover_and_shared_norms_below_cache_boundary() -> None:
    context = await PromptContextAssembler().assemble(
        agent_id="chat-agent",
        agent_type="chat",
        scenario=Scenario.CHAT,
        task_category="chat",
        user_id="local_user",
        session_id="sess-carry",
        self_memory=_SevenMemory(
            session_state=SessionMicroState(
                persona_id="seven",
                session_id="sess-carry",
                state_tag="playful",
                reason="刚一起吐槽完离谱外卖",
                ttl_turns=2,
                updated_at=100.0,
            ),
            shared_norms=[
                {"category": "style", "content": "晚上吐槽时先顺着听，别急着给方案"},
                {"category": "boundary", "content": "不要喊老板"},
            ],
        ),
        tool_result={"tools": []},
        persona_action_tools=[],
        retrieved_memory_payload={},
        persona_name="seven_hacker",
        user_message="今天晚饭吃什么比较省事？",
    )
    layers = PromptContextRenderer().render_prompt_layers(context)

    assert "当前余温" not in layers.system_prompt
    assert "你们的相处默契" not in layers.system_prompt
    assert "- 当前余温（轻松打趣）：刚一起吐槽完离谱外卖" in layers.working_context
    assert "## 你们的相处默契" in layers.working_context
    assert "- 晚上吐槽时先顺着听，别急着给方案" in layers.working_context
    assert "- 不要喊老板" in layers.working_context


@pytest.mark.asyncio
async def test_focused_tool_work_keeps_tone_without_the_previous_topic() -> None:
    state = SessionMicroState("seven", "session-1", "focused", "昨天一起核对的账目", 2, 100.0)
    context = await PromptContextAssembler().assemble(
        agent_id="chat-agent", agent_type="chat", scenario=Scenario.TASK, task_category="task",
        user_id="local_user", session_id=state.session_id, self_memory=_SevenMemory(session_state=state),
        tool_result={"tools": ["file_read"]}, persona_action_tools=["file_read"],
        retrieved_memory_payload={}, persona_name="seven_hacker", user_message="看一下今天的报错日志",
    )
    layers = PromptContextRenderer().render_prompt_layers(context)
    assert "延续专注的语气" in layers.working_context
    assert state.reason not in layers.working_context
    assert state.reason not in layers.system_prompt
