"""Language selection in normal chat and the isolated onboarding preview."""

from unittest.mock import AsyncMock

import pytest

from magi import i18n
from magi.chat_preview.prompt import build_preview_prompt_package
from magi.context.assembler import PromptContextAssembler
from magi.context.renderer import PromptContextRenderer
from magi.context.service import ContextAssemblyService
from magi.personality.communication import ConversationLanguage
from magi.personality.loader import PersonalityConfig
from magi.personality.persona_seed import load_preset
from magi.personality.self_memory import SelfMemory

pytestmark = pytest.mark.asyncio


def _service(config: PersonalityConfig, **kwargs) -> ContextAssemblyService:
    return ContextAssemblyService(
        agent_id="chat", agent_type="chat",
        prompt_context_assembler=PromptContextAssembler(),
        prompt_context_renderer=PromptContextRenderer(),
        memory=SelfMemory("qihao", persona_id="p7", personality_config=config, enable_evolution=False),
        retrieval_memory_provider=None, **kwargs,
    )


async def test_normal_and_preview_share_one_voice_without_rewriting_identity_or_static_rules(monkeypatch):
    root = load_preset("qihao", "zh")
    service = _service(root)
    saved = {"preference": "en"}
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: saved["preference"])
    monkeypatch.setattr("magi.personality.communication.get_preferred_language", lambda: "zh-CN")
    kwargs = dict(user_id="owner", task_category="chat", include_tool_catalog=False,
                  user_message="帮我写一封英文邮件，中文解释语气。", persona_id="p7")
    with i18n.language_context("zh-CN"):
        english = await service.build_prompt_package(**kwargs)
    assert "# Persona: Seven" in english.system_prompt
    assert "Default conversation language: English" in english.working_context
    assert "Default conversation language" not in english.system_prompt
    assert "七号 in Chinese and Seven in English" in english.working_context
    preview = await build_preview_prompt_package(
        persona_config=load_preset("qihao", "en"), user_message=kwargs["user_message"],
        conversation_language=ConversationLanguage("en", "zh"),
    )
    assert preview.system_prompt == english.system_prompt

    saved["preference"] = "zh"
    with i18n.language_context("en"):
        chinese = await service.build_prompt_package(**kwargs)
    assert "# 角色：七号" in chinese.system_prompt
    assert "平时用中文交流" in chinese.working_context
    assert "按指定语言交付" in chinese.working_context
    assert "本轮明确要求优先" in chinese.working_context
    saved["preference"] = "auto"
    automatic = await service.build_prompt_package(**{**kwargs, "user_message": "ok"})
    assert automatic.system_prompt == chinese.system_prompt
    assert "短应答、引文和代码" in automatic.working_context
    assert "平时用中文交流" not in automatic.working_context
    assert {p.prompt_context.metadata["persona_id"] for p in (english, chinese, automatic)} == {"p7"}
    assert root.name == "七号" and root.for_locale("en").name == "Seven"


@pytest.mark.parametrize(
    "locale,question,rule,recall,verbatim",
    [
        ("en", "我昨天读了什么？", "Default conversation language: English",
         "Answer factual recall briefly in the conversation language", "Use the original question"),
        ("zh", "What did I read yesterday?", "平时用中文交流", "用交流语言简短作答", "用 query 传完整原话"),
    ],
)
async def test_written_recall_keeps_query_and_reply_languages_independent(locale, question, rule, recall, verbatim):
    service = _service(load_preset("qihao", "zh"))
    package = await service.build_prompt_package(
        user_id="owner", task_category="chat", user_message=question, tools=["memory_query"],
        require_text_reply=True, conversation_language=ConversationLanguage(locale, "zh"),
    )
    assert rule in package.working_context
    assert recall in package.working_context and verbatim in package.working_context
    assert "in writing, in the user's language" not in package.system_prompt
    assert "用对方使用的语言" not in package.system_prompt


async def test_preference_pinned_before_async_lookup_and_not_inherited_by_another_persona(monkeypatch):
    pref = {"language": "zh"}
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: pref["language"])

    async def change_language(**kwargs):
        pref["language"] = "en"
        return None

    lookup = AsyncMock(return_value={"persona_id": "p4", "slug": "chichi", "config": load_preset("chichi", "zh")})
    service = _service(load_preset("qihao", "zh"), persona_lookup=lookup, session_workspace_provider=change_language)
    kwargs = dict(user_id="owner", session_id="thread", persona_id="p4", task_category="chat", user_message="Hey")
    queued = await service.build_prompt_package(**kwargs)
    later = await service.build_prompt_package(**kwargs)
    assert "# 角色：迟迟" in queued.system_prompt
    assert "# Persona: Cece" in later.system_prompt
    assert "Seven" not in queued.working_context + later.working_context
    assert queued.prompt_context.metadata["persona_id"] == later.prompt_context.metadata["persona_id"] == "p4"


async def test_chat_language_does_not_replace_custom_names_or_override_non_chat_work():
    custom = PersonalityConfig.from_dict({"name": "Custom", "translations": {"zh": {"name": "Not trusted"}}})
    service = _service(custom)
    args = dict(user_id="owner", task_category="general", user_message="A quote: “Hello”")
    package = await service.build_prompt_package(**args, conversation_language=ConversationLanguage("zh", "en"))
    assert "# Persona: Custom" in package.system_prompt
    assert "Default conversation language: Simplified Chinese" in package.working_context
    assert "Not trusted" not in package.system_prompt
    non_chat = await service.build_prompt_package(**args, scenario="code")
    assert non_chat.prompt_context.self_memory.persona_turn_plan.conversation_language is None
