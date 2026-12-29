"""Cancellation, generation limits and budget on the actual provider dispatch path."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent.agent_run_helpers import StubToolNames
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.task_budget import TaskBudgetExceeded, task_execution_budget_scope
from magi.control.cancel import EventCancelToken
from magi.control.run_control import RetractRequested, RetractSignal, null_run_control
from magi.llm.interrupts import CancellationRaised, RetractRaised
from magi.llm.provider_bridge import ProviderResponse
from magi.llm.streaming_events import LLMStreamEvent, emit_stream_event, stream_scope


def _host():
    return FunctionCallingOrchestrator(
        tool_registry=StubToolNames(), llm_adapter=SimpleNamespace(model_name="test", provider_name="test")
    )


def _control():
    control = null_run_control()
    control.cancel_token = EventCancelToken()
    control.retract_signal = RetractSignal()
    return control


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("controlled", [False, True])
async def test_active_call_keeps_adapter_limits_and_reserves_budget_before_dispatch(streaming, controlled):
    host = _host()
    requests = []

    async def respond(**kwargs):
        requests.append(kwargs)
        return ProviderResponse(content="complete")

    async def stream(**kwargs):
        requests.append(kwargs)
        for chunk in ("com", "plete"):
            yield LLMStreamEvent(kind="text_delta", text=chunk)

    host.provider_bridge.chat_response = respond
    host.provider_bridge.chat_response_stream = stream
    second = _host()
    second.provider_bridge.chat_response = respond
    second.provider_bridge.chat_response_stream = stream
    control = _control() if controlled else None
    async with task_execution_budget_scope(max_llm_calls=1), stream_scope(AsyncMock() if streaming else None):
        result = await host._call_llm_without_tools("system", [], control=control)
        assert result["content"] == "complete"
        with pytest.raises(TaskBudgetExceeded, match="llm_calls"):
            await second._call_llm_without_tools("system", [], control=control)
    assert len(requests) == 1
    assert requests[0]["max_tokens"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("reason,retract", [(None, False), ("stop", False), ("stop", True)])
async def test_pre_dispatch_interrupt_preserves_reason_and_budget(streaming, reason, retract):
    host = _host()
    control = _control()
    control.cancel_token.cancel(reason=reason)
    if retract:
        control.retract_signal.request(RetractRequested(reason="withdraw"))
    host.provider_bridge.chat_response = AsyncMock()
    host.provider_bridge.chat_response_stream = AsyncMock()
    async with task_execution_budget_scope(max_llm_calls=1) as budget, stream_scope(AsyncMock() if streaming else None):
        with pytest.raises(RetractRaised if retract else CancellationRaised) as caught:
            await host._call_llm_without_tools("system", [], control=control)
        assert budget.llm_calls == 0
    if retract:
        assert caught.value.payload.reason == "withdraw"
    else:
        assert caught.value.reason == reason
    host.provider_bridge.chat_response.assert_not_called()
    host.provider_bridge.chat_response_stream.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("retract", [False, True])
@pytest.mark.parametrize("progress", ["pending", "first_chunk", "nonstream"])
async def test_interrupt_drains_provider_and_stops_visible_output(progress, retract):
    host = _host()
    control = _control()
    started = asyncio.Event()
    closed = asyncio.Event()
    visible = []

    async def sink(event):
        visible.append(event.text)

    async def pause():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def stream(**kwargs):
        if progress == "first_chunk":
            event = LLMStreamEvent(kind="text_delta", text="before")
            await emit_stream_event(event)
            yield event
        await pause()
        pytest.fail("The stream was not interrupted")

    async def respond(**kwargs):
        await pause()
        pytest.fail("The request was not interrupted")

    host.provider_bridge.chat_response_stream = stream
    host.provider_bridge.chat_response = respond
    async with stream_scope(None if progress == "nonstream" else sink):
        job = asyncio.create_task(host._call_llm_without_tools("system", [], control=control))
        await asyncio.wait_for(started.wait(), 2)
        if retract:
            control.retract_signal.request(RetractRequested(reason="withdraw"))
        else:
            control.cancel_token.cancel(reason="stop")
        with pytest.raises(RetractRaised if retract else CancellationRaised):
            await asyncio.wait_for(job, 2)
    assert closed.is_set()
    assert visible == (["before"] if progress == "first_chunk" else [])
