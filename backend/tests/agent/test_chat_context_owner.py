from __future__ import annotations

import unittest
from unittest.mock import AsyncMock

import pytest

from _shared.chat_handler import assembled_prompt, chat_dependencies
from magi.agent.task_agents.handlers.contracts import ChatExecutionRequest


from magi.agent.task_agents.handlers import (
    ChatRuntimeContext,
    CapabilitySelection,
    GenericFactPayload,
    IncomingFactKind,
    TurnAdmissionDecision,
)
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.context.contracts import PromptPackage
from magi.personality.communication import ConversationLanguage

pytestmark = pytest.mark.usefixtures("bound_chat_reader")


class _FakeLLMAdapter:
    model_name = "fake-model"
    provider_name = "openai"

    async def chat(self, **kwargs):
        _ = kwargs
        return "ok"


class TestChatContextOwner(unittest.IsolatedAsyncioTestCase):
    async def test_chat_handlers_delegate_prompt_assembly_to_context_layer(self):
        agent = ChatTaskAgent(agent_id="u-chat", llm_adapter=_FakeLLMAdapter())
        agent._context_service.build_prompt_package = AsyncMock(  # type: ignore[attr-defined]
            return_value=PromptPackage(
                prompt_context=assembled_prompt(),
                system_prompt="owned-by-context-layer",
                runtime_world_state="world-state",
                working_context="working-context",
                recent_tool_errors_block="",
            )
        )

        context = ChatRuntimeContext(
            latest_fact=None,
            recent_facts=[],
            batch_facts=[],
            agent_id="u-chat",
            agent_type="chat",
            runtime_key="chat:u-chat",
            user_id="u-chat",
            session_id="s-1",
            history=[{"role": "user", "content": "你好"}],
            conversation_history=[{"role": "user", "content": "你好"}],
            recent_tool_errors=[],
            latest_user_message="今天天气怎么样",
            conversation_language=ConversationLanguage("en", "zh"),
            incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
            latest_payload=GenericFactPayload(),
        )
        admission = TurnAdmissionDecision(
            run_kind="unified_agent_run",
            execution_mode=None,
            tools=["weather"],
        )
        capabilities = CapabilitySelection(tools=["weather"], reasoning="weather lookup")

        request = await agent.build_execution_request(context, admission, capabilities)

        agent._context_service.build_prompt_package.assert_awaited_once_with(  # type: ignore[attr-defined]
            user_id="u-chat",
            session_id="s-1",
            user_message="今天天气怎么样",
            attachments=[],
            task_category="general",
            tools=["weather"],
            persona_action_tools=[],
            scenario="chat",
            recent_tool_errors=[],
            workspace_path=None,
            persona_id=None,
            allow_implicit_memory=True,
            conversation_language=ConversationLanguage("en", "zh"),
            require_text_reply=False,
            recent_exchanges=(),
            chat_association=None,
        )
        self.assertTrue(request.system_prompt.startswith("owned-by-context-layer"))
        self.assertIn("## Picture stickers\n", request.system_prompt)
        self.assertEqual(request.runtime_world_state, "world-state")
        self.assertEqual(request.working_context, "working-context")

    async def test_chat_handlers_add_memory_query_guidance_when_capability_is_selected(self):
        agent = ChatTaskAgent(agent_id="u-chat", llm_adapter=_FakeLLMAdapter())
        agent._context_service.build_prompt_package = AsyncMock(  # type: ignore[attr-defined]
            return_value=PromptPackage(
                prompt_context=assembled_prompt(),
                system_prompt="owned-by-context-layer",
                working_context="working-context",
                recent_tool_errors_block="",
            )
        )

        context = ChatRuntimeContext(
            latest_fact=None,
            recent_facts=[],
            batch_facts=[],
            agent_id="u-chat",
            agent_type="chat",
            runtime_key="chat:u-chat",
            user_id="u-chat",
            session_id="s-1",
            history=[{"role": "user", "content": "昨天我看了什么"}],
            conversation_history=[{"role": "user", "content": "昨天我看了什么"}],
            recent_tool_errors=[],
            latest_user_message="昨天我看了什么",
            incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
            latest_payload=GenericFactPayload(),
        )
        admission = TurnAdmissionDecision(
            run_kind="unified_agent_run",
            execution_mode=None,
            tools=["weather", "memory_query"],
        )
        capabilities = CapabilitySelection(
            tools=["weather", "memory_query"],
            reasoning="history lookup",
        )

        request = await agent.build_execution_request(context, admission, capabilities)

        self.assertIn("memory_query", request.capabilities.tools)
        self.assertIn("source of truth", request.system_prompt.lower())

        from magi.agent.task_agents.handlers.handler_helpers import MEMORY_QUERY_GUIDANCE_BLOCK

        self.assertEqual(request.capabilities.tools, ["weather", "memory_query"])
        self.assertEqual(request.system_prompt.count(MEMORY_QUERY_GUIDANCE_BLOCK), 1)
        self.assertTrue(request.working_context.startswith("working-context"))
        self.assertNotIn(MEMORY_QUERY_GUIDANCE_BLOCK, request.working_context)
        self.assertEqual(
            agent._context_service.build_prompt_package.await_args.kwargs["tools"],
            ["weather", "memory_query"],
        )

    async def test_chat_handlers_expose_unavailable_memory_without_implying_no_history(self):
        agent = ChatTaskAgent(agent_id="u-chat", llm_adapter=_FakeLLMAdapter())
        agent._context_service.build_prompt_package = AsyncMock(  # type: ignore[attr-defined]
            return_value=PromptPackage(
                prompt_context=assembled_prompt(),
                system_prompt="owned-by-context-layer",
                working_context="working-context",
                memory_availability="unavailable",
                memory_retrieval_status="failed",
            )
        )

        context = ChatRuntimeContext(
            latest_fact=None,
            recent_facts=[],
            batch_facts=[],
            agent_id="u-chat",
            agent_type="chat",
            runtime_key="chat:u-chat",
            user_id="u-chat",
            session_id="s-1",
            history=[{"role": "user", "content": "你还记得昨天吗"}],
            conversation_history=[{"role": "user", "content": "你还记得昨天吗"}],
            recent_tool_errors=[],
            latest_user_message="你还记得昨天吗",
            incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
            latest_payload=GenericFactPayload(),
        )
        admission = TurnAdmissionDecision(
            run_kind="unified_agent_run",
            execution_mode=None,
            tools=[],
        )
        capabilities = CapabilitySelection(tools=[], reasoning="no memory capability")

        request = await agent.build_execution_request(context, admission, capabilities)

        self.assertIn("Historical memory lookup is unavailable", request.working_context)
        memory_source = next(
            source for source in request.context_sources if source["provider"] == "memory"
        )
        self.assertEqual(memory_source["availability"], "unavailable")
        self.assertEqual(memory_source["implicit_retrieval"], "failed")
        self.assertEqual(memory_source["query_capability"], "unavailable")


async def test_chat_uses_prior_visible_exchanges_only_for_l0_cooldown(tmp_path):
    from types import SimpleNamespace

    from magi.agent.task_agents.handlers import UserMessagePayload
    from magi.agent.task_agents.handlers.handlers import AgentRunHandler
    from magi.context import (
        ContextAssemblyService, ContextRetrievalService, PromptContextAssembler, PromptContextRenderer,
    )
    from magi.memory.l0.attention import AttentionActionType, AttentionKind, AttentionUpdateAction
    from magi.memory.l0.working_memory import L0WorkingMemoryStore
    from magi.utils.model_context_messages import set_runtime_message_provenance

    l0 = L0WorkingMemoryStore(checkpoint_db_path=str(tmp_path / "memory.db"))
    reader = ContextRetrievalService(unified_memory=SimpleNamespace(l0=l0))
    service = ContextAssemblyService(
        agent_id="owner", agent_type="chat", prompt_context_assembler=PromptContextAssembler(),
        prompt_context_renderer=PromptContextRenderer(),
        retrieval_memory_provider=reader.build_retrieved_memory_payload,
    )
    handler = AgentRunHandler(chat_dependencies(context_service=service))
    payload = UserMessagePayload(
        user_id="owner", session_id="s", turn_id="current", content="然后呢？", source="api",
    )
    context = ChatRuntimeContext(
        agent_id="owner", agent_type="chat", runtime_key="chat:owner", user_id="owner", session_id="s",
        history=[], conversation_history=[], recent_facts=[], batch_facts=[],
        latest_fact=None, latest_payload=payload, latest_user_message=payload.content,
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
    )
    request = ChatExecutionRequest(
        mode=None, capabilities=CapabilitySelection(), context=context, admission=TurnAdmissionDecision(run_kind="unified_agent_run", execution_mode=None),
    )
    try:
        summary = "正在讨论海报的署名"
        await l0.apply_attention_actions(
            session_id="s", user_id="owner", last_processed_turn_id="past", expected_revision=0,
            actions=[AttentionUpdateAction(
                action=AttentionActionType.ADD, kind=AttentionKind.FOCUS, summary=summary,
                source_turn_ids=("past",),
            )],
        )
        for role, text in (("user", "改完了。"), ("assistant", "这么快。")):
            message = {"role": role, "content": text}
            set_runtime_message_provenance(message, origin_turn_id="past")
            context.history.append(message)
        package = await handler.build_request(request)
        assert summary in package.working_context
        assert "改完了" not in package.working_context
        context.history[-1]["content"] = "署名还留着吗？"
        cooled = await handler.build_request(request)
        assert summary not in cooled.working_context
        assert "署名" not in cooled.system_prompt + cooled.working_context
        context.latest_user_message = payload.content = "海报的署名还留着。"
        reopened = await handler.build_request(request)
        assert summary in reopened.working_context
        request.admission.allow_memory_lookup = False
        bypassed = await handler.build_request(request)
        assert summary not in bypassed.working_context
    finally:
        await l0.shutdown()
