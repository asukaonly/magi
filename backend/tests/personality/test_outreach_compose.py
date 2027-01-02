import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from magi.personality import outreach_compose as oc
from magi.personality.loader import PersonalityConfig


@pytest.mark.asyncio
async def test_outreach_language_follows_center_preference_without_changing_the_source(monkeypatch):
    from magi.personality.persona_seed import load_preset

    source = load_preset("sichen_studio", "zh")
    monkeypatch.setattr(oc, "get_current_personality_config", lambda: source)
    monkeypatch.setattr(oc, "get_scenario_llm_pool", MagicMock())
    bridge = MagicMock(chat=AsyncMock(return_value="Done."))
    monkeypatch.setattr(oc, "LLMProviderBridge", lambda _: bridge)
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "en")
    await oc.compose_outreach_line(allow_model=True, kind="task_completed", title="检查", facts="OK")
    prompt = bridge.chat.await_args.kwargs["system_prompt"]
    assert "You are Iris" in prompt and "Write in English" in prompt
    assert source.name == "司辰"
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "zh")
    assert oc.render_outreach_line(kind="task_failed", facts="123") == "后台任务未能完成。"


def _fallback_for(kind: str) -> str:
    return oc.render_outreach_line(kind=kind, facts="3 options")


@pytest.mark.asyncio
async def test_fallback_when_persona_missing():
    # No active persona AND resolver returns None -> fallback. (persona_name=None
    # now reads the active persona via get_current_personality_config.)
    with patch.object(oc, "get_current_personality_config", lambda: None), \
         patch.object(oc, "resolve_persona_config", AsyncMock(return_value=None)):
        out = await oc.compose_outreach_line(
            allow_model=True,
            kind="task_completed", title="Find flights", facts="3 options", persona_name=None,
        )
    assert out == _fallback_for("task_completed")


@pytest.mark.asyncio
async def test_fallback_when_llm_raises():
    cfg = PersonalityConfig()
    cfg.name = "Magi"
    cfg.description = "your agent"
    cfg.identity_core.identity_statement = "I help you."
    with patch.object(oc, "resolve_persona_config", AsyncMock(return_value=cfg)), \
         patch.object(oc, "get_scenario_llm_pool", side_effect=RuntimeError("no pool")):
        out = await oc.compose_outreach_line(
            allow_model=True,
            kind="task_completed", title="Find flights", facts="completed", persona_name="Magi",
        )
    assert out == oc.render_outreach_line(kind="task_completed", facts="completed")


@pytest.mark.asyncio
async def test_uses_llm_output_when_available():
    cfg = PersonalityConfig()
    cfg.name = "Magi"
    cfg.description = "your agent"
    cfg.identity_core.identity_statement = "I help you."
    bridge = MagicMock()
    bridge.chat = AsyncMock(return_value="  搞定了你让我查的机票，3 个都在 $400 以内。 ")
    pool = MagicMock()
    pool.get = MagicMock(return_value=MagicMock())
    with patch.object(oc, "resolve_persona_config", AsyncMock(return_value=cfg)), patch.object(
        oc, "get_scenario_llm_pool", return_value=pool
    ), patch.object(oc, "LLMProviderBridge", return_value=bridge):
        out = await oc.compose_outreach_line(
            allow_model=True,
            kind="task_completed",
            title="机票",
            facts="3 个 < $400",
            persona_name="Magi",
        )
    assert out == "搞定了你让我查的机票，3 个都在 $400 以内。"
    assert bridge.chat.await_count == 1

    from magi.config.models import LLMScenario

    pool.get.assert_called_once_with(LLMScenario.AUXILIARY)
    call = bridge.chat.await_args.kwargs
    assert "You are Magi: your agent" in call["system_prompt"]
    assert "I help you." in call["system_prompt"]
    assert "do NOT invent results, numbers, or outcomes" in call["system_prompt"]
    assert call["messages"] == [
        {
            "role": "user",
            "content": "The task finished successfully.\nTask: 机票\nFacts: 3 个 < $400",
        }
    ]


@pytest.mark.asyncio
async def test_persona_name_none_uses_active_persona_not_fallback(monkeypatch):
    # REGRESSION (production defect): persona_name=None must resolve the ACTIVE
    # persona via get_current_personality_config(), NOT resolve_persona_config(None)
    # (which returns None and would silently force the un-personified fallback for
    # every proactive message). This test does NOT mock the persona resolution — it
    # sets a real active persona, so it would FAIL if the None-path reverts.
    from magi.personality import active_persona

    cfg = PersonalityConfig()
    cfg.name = "Magi"
    cfg.description = "your agent"
    cfg.identity_core.identity_statement = "I help you."
    bridge = MagicMock()
    bridge.chat = AsyncMock(return_value="persona-voiced line")
    pool = MagicMock()
    pool.get = MagicMock(return_value=MagicMock())
    monkeypatch.setattr(oc, "get_scenario_llm_pool", lambda: pool)
    monkeypatch.setattr(oc, "LLMProviderBridge", lambda adapter: bridge)

    active_persona.set_current_personality("magi", cfg)
    try:
        out = await oc.compose_outreach_line(
            allow_model=True,
            kind="task_completed", title="t", facts="f", persona_name=None,
        )
    finally:
        active_persona.clear_active_persona()

    assert out == "persona-voiced line"   # reached the LLM via active persona, NOT fallback
    assert bridge.chat.await_count == 1


@pytest.mark.asyncio
async def test_freeform_outreach_uses_author_text_and_keeps_the_grounding_guard(monkeypatch):
    source = PersonalityConfig.from_dict({
        "name": "Oak", "description": "Old card",
        "identity_core": {"prompt_mode": "freeform", "identity_statement": "  Quiet.\n\nBrief."},
    })
    monkeypatch.setattr(oc, "get_current_personality_config", lambda: source)
    monkeypatch.setattr(oc, "get_scenario_llm_pool", MagicMock())
    bridge = MagicMock(chat=AsyncMock(return_value="Done."))
    monkeypatch.setattr(oc, "LLMProviderBridge", lambda _: bridge)
    await oc.compose_outreach_line(allow_model=True, kind="task_completed", title="Check", facts="OK")
    system = bridge.chat.await_args.kwargs["system_prompt"]
    assert "  Quiet.\n\nBrief." in system and "Old card" not in system
    assert system.index("</user_persona>") < system.index(oc._GROUNDING_GUARD)


@pytest.mark.asyncio
async def test_personal_task_reminder_compose_and_fallback(monkeypatch):
    cfg = PersonalityConfig()
    cfg.name = "七号"
    cfg.description = "你的伙伴"
    bridge = MagicMock(chat=AsyncMock(return_value="该喝水啦。"))
    pool = MagicMock()
    pool.get = MagicMock(return_value=MagicMock())
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: "zh")
    assert oc.render_outreach_line(kind="personal_task_reminder", title="喝水", facts="喝水") == "提醒：喝水"

    with patch.object(oc, "get_current_personality_config", lambda: cfg), \
         patch.object(oc, "get_scenario_llm_pool", return_value=pool), \
         patch.object(oc, "LLMProviderBridge", return_value=bridge):
        out = await oc.compose_outreach_line(
            allow_model=True, kind="personal_task_reminder", title="喝水", facts="喝水",
        )
    assert out == "该喝水啦。"
    call = bridge.chat.await_args.kwargs
    assert oc._REMINDER_GROUNDING_GUARD in call["system_prompt"]
    assert call["messages"] == [{"role": "user", "content": "A personal reminder is due now.\nReminder: 喝水"}]
