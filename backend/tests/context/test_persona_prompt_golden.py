from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.context.assembler import PromptContextAssembler, PromptContextRenderer
from magi.context.scenarios import Scenario
from magi.personality.loader import PersonalityConfig
from magi.personality.reflection_policy import PersonaChatState
from magi.personality.session_state import SessionMicroState


def _load_persona_config(language: str, filename: str) -> PersonalityConfig:
    preset_path = Path(__file__).resolve().parents[2] / "personalities" / language / filename
    return PersonalityConfig.from_dict(json.loads(preset_path.read_text(encoding="utf-8")))


def _load_qihao_config() -> PersonalityConfig:
    return _load_persona_config("zh", "qihao.json")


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
    persona_id = "qihao"
    personality_name = "qihao"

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
        return _load_qihao_config()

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


async def _render_qihao_layers(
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
        persona_name="qihao",
        user_message=user_message,
    )
    return PromptContextRenderer().render_prompt_layers(context)


async def _render_qihao_prompt(
    *,
    user_message: str,
    scenario: str = Scenario.CHAT,
    task_category: str = "chat",
    tools: list[str] | None = None,
    relationship: dict[str, Any] | None = None,
    milestones: list[dict[str, Any]] | None = None,
) -> str:
    layers = await _render_qihao_layers(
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
async def test_qihao_prompt_keeps_ordinary_chat_low_intensity() -> None:
    layers = await _render_qihao_layers(user_message="今天晚饭吃什么比较省事？")
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    assert "# 基本设定" in layers.system_prompt
    assert "# 角色：七号" in layers.system_prompt
    assert "## 常驻语感参考" not in layers.system_prompt
    assert "# 本轮指引" in layers.working_context
    assert "- 当前模式（chat）：" in layers.working_context
    assert "有自己懒得接的茬" in layers.working_context
    assert "Situation Strength" not in prompt
    assert "Persona Intensity" not in prompt
    assert "你喜欢吃什么" not in prompt
    assert "## 情境变化参考" not in layers.working_context
    assert "所有阴阳怪气消失" not in prompt
    assert "不必复述对方的话来证明你听懂了" in layers.system_prompt
    assert "你可以有立场，也可以犹豫，或只是听着" in layers.system_prompt
    assert "被问到 AI 身份时用角色自己的口吻如实回应" in layers.system_prompt
    assert "没说的前提和心情别替人定" in layers.system_prompt
    assert "按要求一次给全" in layers.system_prompt
    assert "提醒等操作有成功确认才能说已办好" in layers.system_prompt
    assert "在任何关系阶段都要诚实认错" in layers.system_prompt
    assert "不为了演性格故意答错" in layers.system_prompt
    assert "Contrast Examples" not in prompt
    assert "4 PM." not in prompt
    assert "看番？行啊" not in prompt


@pytest.mark.asyncio
async def test_qihao_prompt_uses_analysis_register_without_play_trigger_for_architecture() -> None:
    layers = await _render_qihao_layers(
        user_message="继续分析 persona runtime architecture 怎么切",
        scenario=Scenario.ANALYSIS,
        task_category="analysis",
    )

    assert "- 当前模式（analysis）：" in layers.working_context
    assert "chat：" not in layers.working_context
    assert "- focused_work" in layers.working_context
    assert "本轮保持一条完整消息" in layers.working_context
    assert "absurdity" not in layers.working_context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message,fatigue", [("今天心情好差，什么都不想干", False), ("我靠咖啡续命啊", True)]
)
async def test_emotional_context_selects_quiet_persona_behavior(message, fatigue) -> None:
    layers = await _render_qihao_layers(user_message=message)
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    assert "- emotional：" in layers.working_context
    assert "## 条件收敛提示" in layers.working_context
    assert "## 收敛要求" not in layers.working_context
    assert "- emotional_support" in layers.working_context
    assert "sarcasm=none_to_light" in layers.working_context
    assert "区分玩笑式抱怨与真正难受" in layers.working_context

    if fatigue:
        assert "第几杯了" not in layers.working_context
    assert "你喜欢吃什么" not in prompt


@pytest.mark.asyncio
async def test_qihao_prompt_does_not_treat_generic_difficulty_as_fatigue() -> None:
    layers = await _render_qihao_layers(user_message="这个问题有点困难，随便聊聊")

    assert "- 当前模式（chat）：" in layers.working_context
    assert "emotional：" not in layers.working_context


@pytest.mark.asyncio
async def test_explicit_seriousness_renders_a_clamp_separately_from_candidates() -> None:
    layers = await _render_qihao_layers(user_message="别开玩笑，我今天心情好差。")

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
            "xiaoman.json",
            "小满",
            "随便聊聊",
            "爱逛老街",
            ["我在", "服务队列", "固定追加在场确认句", "全家还在跟着念", "先把自己的猜法", "猜得没把握"],
        ),
        (
            "en",
            "xiaoman_en.json",
            "Xiaoman",
            "Let's talk for a minute.",
            "wandering old streets",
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("slug", "interest", "tension"),
    [
        ("xiaoman", "老街", "舍不得"),
        ("qihao", "独立游戏", "接不住"),
        ("chichi", "夜市", "忘了"),
        ("sichen_studio", "说法相反", "看轻了"),
    ],
)
async def test_chinese_seeds_express_interests_and_tensions_without_scripts(slug, interest, tension):
    config = _load_persona_config("zh", f"{slug}.json")
    assert all(not r.examples for r in config.registers.values())
    layers = await _render_persona_layers(
        language="zh", filename=f"{slug}.json", persona_name=slug, user_message="随便聊聊",
    )
    for detail in [interest, tension, *config.identity_core.attention_biases]:
        assert detail in layers.system_prompt
    assert "[User:" not in layers.system_prompt
    assert "## 本轮相关示例" not in layers.working_context


@pytest.mark.asyncio
async def test_qihao_prompt_suppresses_play_shift_during_tool_execution() -> None:
    layers = await _render_qihao_layers(
        user_message="这个错误处理写得很离谱，直接帮我改代码",
        scenario=Scenario.TASK,
        task_category="code",
        tools=["edit_file"],
    )

    assert "- 当前模式（task）：" in layers.working_context
    assert "chat：" not in layers.working_context
    assert "- focused_work" in layers.working_context
    assert "## 情境变化参考" not in layers.working_context


@pytest.mark.asyncio
async def test_qihao_prompt_crisis_register_suppresses_performance() -> None:
    layers = await _render_qihao_layers(user_message="紧急，我的密码泄露了，账号可能被盗")

    assert "- 必须遵循模式（crisis）：" in layers.working_context
    assert "- crisis (" in layers.working_context
    assert "persona_intensity_max=0" in layers.working_context
    assert "sarcasm=none" in layers.working_context
    assert "止损步骤" in layers.working_context
    assert "本轮保持一条完整消息" in layers.working_context


@pytest.mark.asyncio
async def test_qihao_prompt_close_stage_renders_closeness_guidance() -> None:
    layers = await _render_qihao_layers(
        user_message="随便聊聊",
        relationship={"trust_level": 0.8, "total_interactions": 80, "active_days": 5},
        milestones=[{"key": "closeness_turning_point"}],
    )
    prompt = f"{layers.system_prompt}\n{layers.working_context}"

    assert "## 关系阶段（交心）" in layers.working_context
    assert "愿意让对方教自己一手" in layers.working_context
    assert "说在乎时用不着再拐个弯" in layers.working_context
    assert "打字然后删掉" not in prompt
    assert "一连串更离谱" not in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message",
    ["外卖点了个微辣，辣得我灵魂出窍", "先忙去了，回头聊", "你刚才那句让我有点不舒服。",
     "我只是想吐槽，没让你修。", "这张照片里的云很漂亮"],
)
async def test_qihao_prompt_leaves_social_reactions_to_the_reply_model(message):
    layers = await _render_qihao_layers(user_message=message)
    assert "## 常驻语感参考" not in layers.system_prompt
    assert "## 本轮相关示例" not in layers.working_context
    assert "哪家这么阴间" not in layers.system_prompt
    assert "在任何关系阶段都要诚实认错" in layers.system_prompt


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
async def test_qihao_prompt_renders_carryover_and_shared_norms_below_cache_boundary() -> None:
    state = PersonaChatState(norms=[
        {"category": "style", "content": "晚上吐槽时先顺着听，别急着给方案"},
        {"category": "boundary", "content": "不要喊老板"},
    ])
    journal = SimpleNamespace(chat_state=AsyncMock(return_value=state))
    context = await PromptContextAssembler(persona_journal_service_factory=lambda: journal).assemble(
        agent_id="chat-agent",
        agent_type="chat",
        scenario=Scenario.CHAT,
        task_category="chat",
        user_id="local_user",
        session_id="sess-carry",
        self_memory=_SevenMemory(
            session_state=SessionMicroState(
                persona_id="qihao",
                session_id="sess-carry",
                state_tag="playful",
                reason="刚一起吐槽完离谱外卖",
                ttl_turns=2,
                updated_at=100.0,
            ),
        ),
        tool_result={"tools": []},
        persona_action_tools=[],
        retrieved_memory_payload={},
        persona_name="qihao",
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
    state = SessionMicroState("qihao", "session-1", "focused", "昨天一起核对的账目", 2, 100.0)
    context = await PromptContextAssembler().assemble(
        agent_id="chat-agent", agent_type="chat", scenario=Scenario.TASK, task_category="task",
        user_id="local_user", session_id=state.session_id, self_memory=_SevenMemory(session_state=state),
        tool_result={"tools": ["file_read"]}, persona_action_tools=["file_read"],
        retrieved_memory_payload={}, persona_name="qihao", user_message="看一下今天的报错日志",
    )
    layers = PromptContextRenderer().render_prompt_layers(context)
    assert "延续专注的语气" in layers.working_context
    assert state.reason not in layers.working_context
    assert state.reason not in layers.system_prompt
