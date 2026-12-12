"""Coordinator delivery integration tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.agent.run_triggers import build_user_message_trigger
from magi.agent.task_agents.common import (
    ExecutionHandlerRegistry, ExecutionResult, IncomingFactKind, UserMessagePayload,
)
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.channels.chat_delivery_dispatcher import ChatDeliveryDispatcher
from magi.chat.task_agent.context_assembler import ChatContextAssembler
from magi.chat.task_agent.coordinator import ChatExecutionCoordinator
from magi.chat.task_agent.fact_classifier import ChatFactClassifier
from magi.chat.task_agent.postprocess_service import ChatPostProcessService
from magi.delivery.contracts import DeliveryFanoutResult
from magi.delivery.routing import build_delivery_plan
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.endpoints import EndpointRef


@pytest.mark.asyncio
async def test_coordinator_request_execution_defers_final_delivery_to_postprocess() -> None:
    """Execution returns its result; only the postprocess entry point sends it."""
    outcome = ExecutionResult(mode=None, response_text="final answer")
    handler = SimpleNamespace(execute=AsyncMock(return_value=outcome))
    delivered = DeliveryFanoutResult()
    dispatcher = SimpleNamespace(deliver_final_response=AsyncMock(return_value=delivered))
    coordinator = ChatExecutionCoordinator(
        tool_registry=ToolRegistry(),
        fact_classifier=ChatFactClassifier(),
        handler_registry=ExecutionHandlerRegistry(),
        agent_run_handler=handler,
        delivery_dispatcher=dispatcher,
    )
    context = SimpleNamespace(session_id="session-1", session_run_id="run-1")
    request = SimpleNamespace(mode=None, context=context)

    assert await coordinator.execute_request(request) is outcome
    handler.execute.assert_awaited_once_with(request)
    dispatcher.deliver_final_response.assert_not_awaited()

    content = DeliveryContent(text=outcome.response_text, turn_id="turn-1", message_id="message-1")
    assert await coordinator.deliver_final_chat_response(context, content=content) is delivered
    dispatcher.deliver_final_response.assert_awaited_once()
    call = dispatcher.deliver_final_response.await_args
    assert call.args[0].context is context
    assert call.kwargs == {
        "response_text": "final answer",
        "attachments": content.attachments,
        "content": content,
        "exclude_chat_sse": False,
    }


def _owner_turn(
    text: str = "Where did I park yesterday?", targets: tuple[EndpointRef, ...] | None = None,
) -> ChatRuntimeContext:
    payload = UserMessagePayload(
        user_id="owner", session_id="s", turn_id="t", content=text, source="api", delivery_targets=targets,
    )
    trigger = build_user_message_trigger(
        source=payload.source, requester="owner", content=text, turn_id="t", delivery_targets=targets,
    )
    return ChatRuntimeContext(
        agent_id="owner", agent_type="chat", runtime_key="chat:owner", user_id="owner", session_id="s",
        history_key="owner::s", history=[], conversation_history=[], recent_facts=[], batch_facts=[],
        latest_fact=None, latest_payload=payload, latest_user_message=text,
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE, active_run=AgentRun("s", "run", trigger=trigger),
    )


def _coordinator(dispatcher: ChatDeliveryDispatcher) -> ChatExecutionCoordinator:
    return ChatExecutionCoordinator(
        tool_registry=ToolRegistry(), fact_classifier=ChatFactClassifier(),
        handler_registry=ExecutionHandlerRegistry(), agent_run_handler=SimpleNamespace(),
        delivery_dispatcher=dispatcher,
    )


_EXTERNAL = EndpointRef("work", "channel", "group")


@pytest.mark.asyncio
@pytest.mark.parametrize("unavailable", [False, True])
async def test_inherited_or_unresolved_destinations_disable_only_host_fact_check(unavailable: bool) -> None:
    prefs = AsyncMock(return_value={"delivery_targets": [_EXTERNAL.to_dict()]})
    if unavailable:
        prefs.side_effect = ValueError("Invalid delivery preferences")
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn()
    decision = await _coordinator(dispatcher).admit_context(context)
    assert not decision.verify_personal_fact and decision.allow_memory_lookup
    assert decision.required_memory_query is None and context.owner_recall_delivery_plan is None
    prefs.assert_awaited_once_with("owner")


@pytest.mark.asyncio
@pytest.mark.parametrize("force_native", [False, True])
async def test_host_fact_check_pins_native_plan_until_response_persistence(force_native: bool) -> None:
    external = {"delivery_targets": [_EXTERNAL.to_dict()]}
    prefs = AsyncMock(return_value=external if force_native else {})
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn(targets=() if force_native else None)
    assert (await _coordinator(dispatcher).admit_context(context)).verify_personal_fact
    prefs.return_value = external
    service = ChatPostProcessService(
        agent_id="owner", context_assembler=ChatContextAssembler(), get_event_emitter=lambda: None,
        get_task_agent_manager=lambda: None, get_source_hub=lambda: None,
        plan_delivery=dispatcher.resolve_delivery_plan,
    )
    prepared = SimpleNamespace(turn_id="t")
    await service._prepare_chat_delivery_state(context, prepared)
    assert prepared.delivery_plan == build_delivery_plan(session_id="s", user_id="owner")
    prefs.assert_awaited_once_with("owner")


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    "How do I make tea?", "Please check my records for my train seat.", "不要查我的记录，我上次去了哪？",
])
async def test_other_turns_do_not_resolve_destinations_early(text: str) -> None:
    prefs = AsyncMock()
    dispatcher = ChatDeliveryDispatcher(delivery_router=SimpleNamespace(), user_prefs_provider=prefs)
    context = _owner_turn(text)
    assert not (await _coordinator(dispatcher).admit_context(context)).verify_personal_fact
    prefs.assert_not_awaited()
