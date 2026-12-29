"""Verify memory-query guidance stays in the right layer.

The memory_query tool schema owns tool-specific parameter rules such as
passing the user's query verbatim and choosing query_mode. The chat prompt keeps
only turn-level guidance about source-of-truth handling and tool ordering.
"""

from __future__ import annotations

from types import SimpleNamespace

from magi.agent.task_agents.handlers.run_contracts import AgentRun
import pytest


# ---------------------------------------------------------------------------
# The short turn-level guidance block is attached whenever memory_query is in
# the selected tools, regardless of how the upstream router classified the turn.
# Tool-specific parameter details stay in the tool schema.
# ---------------------------------------------------------------------------


class _FakeContextService:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def build_prompt_package(self, **kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(dict(kwargs))
        return SimpleNamespace(
            prompt_context={},
            system_prompt="sys",
            runtime_world_state="world",
            working_context="working",
        )


class _FakePromptService:
    def augment_working_context_with_reply_context(
        self,
        *,
        working_context,
        reply_context=None,
        recent_tool_state=None,
    ):
        _ = (reply_context, recent_tool_state)
        return working_context


def _build_context(message: str = "do you remember when we talked about X"):
    from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
    from magi.agent.task_agents.common import (
        IncomingFactKind,
        UserMessagePayload,
    )

    return ChatRuntimeContext(
        latest_fact=None,
        recent_facts=[],
        batch_facts=[],
        agent_id="local_user",
        agent_type="chat",
        runtime_key="chat:local_user",
        user_id="local_user",
        session_id="session-1",
        history_key="local_user::session-1",
        history=[],
        conversation_history=[],
        recent_tool_errors=[],
        latest_user_message=message,
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
        latest_payload=UserMessagePayload(
            user_id="local_user",
            session_id="session-1",
            content=message,
            turn_id="turn-1",
        ),
    )


def _build_handler():
    from magi.agent.task_agents.handlers.handlers import AgentRunHandler

    return AgentRunHandler(
        SimpleNamespace(
            context_service=_FakeContextService(),
            prompt_service=_FakePromptService(),
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("selected_tools", [["memory_query"], ["web-search"], [], ["personal_task_query", "attention_watch_query"]])
async def test_selected_capabilities_control_guidance_in_prepared_working_context(selected_tools):
    from magi.agent.task_agents.handlers.contracts import TurnAdmissionDecision
    from magi.agent.task_agents.handlers.handler_helpers import (
        MEMORY_QUERY_GUIDANCE_BLOCK,
    )
    from magi.agent.task_agents.common import CapabilitySelection

    handler = _build_handler()
    request = await handler.build_request(
        SimpleNamespace(
            mode=None,
            context=_build_context(),
            admission=TurnAdmissionDecision(
                run_kind="unified_agent_run",
                execution_mode=None,
                reasoning="recall",
            ),
            capabilities=CapabilitySelection(
                tools=selected_tools,
                reasoning="recall",
            ),
        )
    )
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    expected_count = 1 if "memory_query" in selected_tools else 0
    assert "Without a host receipt, do not claim persistence, failure" in request.system_prompt
    assert "separate standalone remember request" not in request.system_prompt
    assert "Only confirm a memory withdrawal after the host reports success for this request." in request.system_prompt
    assert request.system_prompt.count(MEMORY_QUERY_GUIDANCE_BLOCK) == expected_count
    assert request.working_context.startswith("working")
    assert MEMORY_QUERY_GUIDANCE_BLOCK not in request.working_context
    assert MEMORY_QUERY_GUIDANCE_BLOCK not in request.runtime_world_state
    assert request.selected_tools == selected_tools
    watch_guidance = "No notification is not evidence that an event did not happen"
    assert (watch_guidance in request.system_prompt) == ("personal_task_query" in selected_tools)
    assert watch_guidance not in request.working_context
    if "personal_task_query" in selected_tools:
        assert "Query attention_watch_query before claiming" in request.system_prompt
        assert "Never imply continuous coverage" in request.system_prompt
    assert handler._deps.context_service.calls[0]["tools"] == selected_tools
    from _shared.provider_tools import provider_tools
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(MemoryQueryTool)
    definitions = await provider_tools(registry, request.selected_tools)
    assert bool(definitions) == expected_count
    schema = MemoryQueryTool().get_schema().json_input_schema()
    if expected_count:
        assert definitions[0]["input_schema"] == schema
    for parameter in ("query", "query_mode"):
        description = schema["properties"][parameter]["description"]
        assert description not in request.working_context
        assert description not in request.system_prompt
    if expected_count:
        assert "source of truth" in request.system_prompt
        assert "not proof" in request.system_prompt
        assert "fact_guidance" in request.system_prompt
        assert "leave unsupported details open" in request.system_prompt
        assert "call `memory_query` before answering" in request.system_prompt
        assert "complete original question verbatim" in request.system_prompt
        assert "Do not guess a date, account, source, session or other filter" in request.system_prompt
        assert "Skip memory lookup for general questions" in request.system_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("feedback", [False, True])
async def test_opt_out_and_answer_feedback_disable_both_implicit_and_tool_reads(feedback):
    from magi.agent.task_agents.common import CapabilitySelection
    from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
    from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
    from magi.control.run_control import null_run_control

    handler = _build_handler()
    handler._deps.model_context_port_factory = None
    handler._deps.run_plan_store = None
    context = _build_context("查我的记忆，我上次在哪？" if feedback else "请不要查我的记录。")
    context.active_run = AgentRun(context.session_id, "run-1")
    if feedback:
        context.recall_feedback = SimpleNamespace(valid=False)
    admission = ChatTurnAdmissionService().resolve(context)
    request = await handler.build_request(SimpleNamespace(
        mode=None, context=context, admission=admission,
        capabilities=CapabilitySelection(tools=["memory_query", "current_time"], reasoning="test"),
    ))
    assert request.selected_tools == ["current_time"]
    assert handler._deps.context_service.calls[0]["allow_implicit_memory"] is False
    assert handler._deps.context_service.calls[0]["tools"] == ["current_time"]
    request.system_prompt += SYSTEM_PROMPT_CACHE_BOUNDARY
    run = handler._build_agent_run_request(
        request, execution_workspace=None, turn_id="turn-1", control=null_run_control(),
    )
    assert not run.allow_memory_lookup and run.initial_read is None
    assert run.context_sources[0]["query_capability"] == "unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("registered", [True, False])
async def test_only_registered_guided_turns_request_a_written_reply(registered: bool) -> None:
    from magi.agent.task_agents.common import CapabilitySelection
    from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
    from magi.events.first_context import FIRST_CONTEXT_QUESTIONS

    handler = _build_handler()
    context = _build_context("Call me Ali.")
    context.latest_payload.interaction_kind = "first_context_story"
    context.latest_payload.first_context = {
        "question_id": "preferred_name",
        "question_text": next(iter(FIRST_CONTEXT_QUESTIONS["preferred_name"])) if registered else "Unregistered",
    }
    request = await handler.build_request(SimpleNamespace(
        mode=None, context=context, admission=ChatTurnAdmissionService().resolve(context),
        capabilities=CapabilitySelection(tools=["current_time"], reasoning="test"),
    ))
    assert handler._deps.context_service.calls[0]["require_text_reply"] is registered
    assert ("# First Conversation Context" in request.working_context) is registered
    assert ("[[STICKER:" not in request.system_prompt) is registered
    assert request.selected_tools == ["current_time"]


@pytest.mark.asyncio
@pytest.mark.parametrize("question,incident", [
    ("What did I name the paper I submitted last week?", False),
    ("My phone was stolen. Where did I put my watch?", True),
])
async def test_personal_question_keeps_capabilities_but_skips_unrelated_implicit_memory(question, incident):
    from magi.agent.task_agents.common import CapabilitySelection
    from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService

    context = _build_context(question)
    admission = ChatTurnAdmissionService().resolve(context)
    handler = _build_handler()
    tools = ["current_time", "memory_query"]
    request = await handler.build_request(SimpleNamespace(
        mode=None, context=context, admission=admission,
        capabilities=CapabilitySelection(tools=tools, reasoning="test"),
    ))
    assert admission.reported_incident is incident
    assert admission.requires_memory_evidence is not incident
    assert handler._deps.context_service.calls[0]["allow_implicit_memory"] is False
    assert request.selected_tools == tools
    assert "without a completed query" in request.system_prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "device,pref,message,expected",
    [
        ("zh-CN", "en", "我昨天说了什么？", "en"),
        ("en", "zh", "What happened yesterday?", "zh-CN"),
        ("en", "auto", "我昨天说了什么？", "zh-CN"),
        ("zh-CN", "auto", "What happened yesterday?", "en"),
        ("en", "auto", "OK", "zh-CN"),
    ],
)
async def test_chat_receipts_and_guidance_share_a_pinned_preference(monkeypatch, device, pref, message, expected, bound_chat_reader):
    from magi import i18n
    from magi.agent.execution.function_calling.responses import unconfirmed_message
    from magi.agent.task_agents.common import CapabilitySelection
    from magi.agent.task_agents.handlers.contracts import TurnAdmissionDecision
    from magi.chat.task_agent.chat_task_agent import ChatTaskAgent

    current = {"value": pref}
    monkeypatch.setattr("magi.personality.communication.get_user_preference", lambda *_: current["value"])
    monkeypatch.setattr("magi.personality.communication.get_preferred_language", lambda: "zh-CN")
    agent = ChatTaskAgent(agent_id="local_user")
    context = _build_context(message)
    handler = _build_handler()
    with i18n.language_context(device):
        async with agent.execution_scope(context):
            current["value"] = "zh" if expected == "en" else "en"
            await handler.build_request(SimpleNamespace(
                mode=None, context=context,
                admission=TurnAdmissionDecision(run_kind="unified_agent_run", execution_mode=None, reasoning="recall"),
                capabilities=CapabilitySelection(tools=["memory_query"], reasoning="recall"),
            ))
            pinned = handler._deps.context_service.calls[0]["conversation_language"]
            assert pinned.preference == pref
            assert unconfirmed_message(message) == i18n.t("chat.action.unconfirmed", language=expected)
            for key in ("chat.remember.clarify", "chat.forget.unconfirmed", "chat.lookup.failed"):
                assert i18n.t(key) == i18n.t(key, language=expected)
        assert i18n.get_current_language() == device
