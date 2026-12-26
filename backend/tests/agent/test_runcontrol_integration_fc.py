"""Integration coverage for unified agent-run control signals."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from agent.agent_run_helpers import run_agent

from magi.agent.execution.function_calling import (
    ExecutionOutcome,
    FunctionCallingOrchestrator,
)
from magi.control.run_control import (
    RetractRequested,
    RetractSignal,
    SuspendRequested,
    SuspendSignal,
    null_run_control,
)
from magi.agent.turn_input import UserTurnInput


class _FakeToolRegistry:
    def is_skill(self, _tool_name: str) -> bool:
        return False

    def get_tool_info(self, _tool_name: str):
        return None


def _build_orchestrator() -> FunctionCallingOrchestrator:
    return FunctionCallingOrchestrator(
        tool_registry=_FakeToolRegistry(),
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
    )


def _patch_trace_and_event_helpers(monkeypatch, orchestrator: FunctionCallingOrchestrator) -> None:
    async def _noop_async(*args, **kwargs):
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_llm_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)


@pytest.mark.asyncio
async def test_execute_loop_returns_retracted_outcome_when_retract_signal_set(
    monkeypatch,
) -> None:
    """When RetractSignal is set, the FC loop must exit at the next
    iteration boundary with ExecutionOutcome(status='retracted')."""
    orchestrator = _build_orchestrator()
    _patch_trace_and_event_helpers(monkeypatch, orchestrator)

    async def _never_called(**_kwargs):
        raise AssertionError("LLM should not be called when retract is already set")

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _never_called)

    control = null_run_control()
    retract = RetractSignal()
    retract.request(RetractRequested(reason="user_retract"))
    control.retract_signal = retract

    outcome = await run_agent(orchestrator,
        turn=UserTurnInput(text="hi", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=[],
        user_id="u",
        conversation_history=[],
        max_iterations=5,
        control=control,
    )

    assert isinstance(outcome, ExecutionOutcome)
    assert outcome.status == "retracted"
    # Snapshot is preserved so DeliveryRouter could roll back partial output.
    assert outcome.snapshot is not None


@pytest.mark.asyncio
async def test_execute_loop_returns_suspended_outcome_when_suspend_signal_set(
    monkeypatch,
) -> None:
    """When SuspendSignal is set, the FC loop must exit at the next
    iteration boundary with ExecutionOutcome(status='suspended')."""
    orchestrator = _build_orchestrator()
    _patch_trace_and_event_helpers(monkeypatch, orchestrator)

    async def _never_called(**_kwargs):
        raise AssertionError("LLM should not be called when suspend is already set")

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _never_called)

    control = null_run_control()
    suspend = SuspendSignal()
    suspend.request(SuspendRequested(reason="window_closed"))
    control.suspend_signal = suspend

    outcome = await run_agent(orchestrator,
        turn=UserTurnInput(text="hi", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=[],
        user_id="u",
        conversation_history=[],
        max_iterations=5,
        control=control,
    )

    assert outcome.status == "suspended"
    assert outcome.snapshot is not None


@pytest.mark.asyncio
async def test_execute_loop_returns_retracted_when_retract_fires_during_llm_call(
    monkeypatch,
) -> None:
    """Withdrawal during the provider call must win at this step."""
    orchestrator = _build_orchestrator()
    _patch_trace_and_event_helpers(monkeypatch, orchestrator)

    control = null_run_control()
    retract = RetractSignal()
    control.retract_signal = retract

    # Fake the LLM call to set the retract signal DURING the call.
    call_count = 0

    async def _fake_call_llm_with_tools(**_kwargs):
        nonlocal call_count
        call_count += 1
        # Set retract during the LLM call. The orchestrator should
        # observe it at the next iteration boundary and return retracted.
        retract.request(RetractRequested(reason="user_retract"))
        return {
            "assistant_message": {"role": "assistant", "content": "ack"},
            "content": "ack",
            "tool_calls": [],
            "llm_trace": {"model": "fake-model"},
        }

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)

    outcome = await run_agent(orchestrator,
        turn=UserTurnInput(text="hi", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=[],
        user_id="u",
        conversation_history=[],
        max_iterations=3,
        control=control,
    )

    assert outcome.status == "retracted"
    # The LLM was called exactly once (the first iteration); the second
    # iteration short-circuits on retract before another LLM call.
    assert call_count == 1


@pytest.mark.asyncio
async def test_execute_loop_repairs_incomplete_history_before_model_call(
    monkeypatch,
) -> None:
    orchestrator = _build_orchestrator()
    _patch_trace_and_event_helpers(monkeypatch, orchestrator)
    captured_messages: list[dict[str, object]] = []

    async def _fake_call_llm_with_tools(*, messages, **_kwargs):
        captured_messages.extend(messages)
        return {
            "assistant_message": {"role": "assistant", "content": "recovered"},
            "content": "recovered",
            "tool_calls": [],
            "llm_trace": {"model": "fake-model"},
        }

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)

    outcome = await run_agent(
        orchestrator,
        turn=UserTurnInput(text="continue", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=[],
        user_id="u",
        conversation_history=[
            {"role": "user", "content": "long task"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call-pending",
                        "type": "function",
                        "function": {"name": "inspect", "arguments": "{}"},
                    }
                ],
            },
            {"role": "user", "content": "[Runtime outcome] Run cancelled."},
        ],
        max_iterations=2,
        control=null_run_control(),
    )

    assert outcome.status == "completed"
    assert not any(message.get("tool_calls") for message in captured_messages)
    captured_contents = [message.get("content") for message in captured_messages]
    assert captured_contents[:2] == [
        "long task",
        "[Runtime outcome] Run cancelled.",
    ]
    assert captured_contents[-1] == "continue"


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("retract", [False, True])
async def test_stopped_provider_is_interrupted_before_first_byte(monkeypatch, stream, fallback, retract):
    import asyncio
    from unittest.mock import AsyncMock

    from magi.agent.execution.task_budget import task_execution_budget_scope
    from magi.control.cancel import EventCancelToken
    from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderToolCall, ToolStreamResult
    from magi.llm.streaming_events import LLMStreamEvent, stream_scope

    started, release, closed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    host = _build_orchestrator()
    _patch_trace_and_event_helpers(monkeypatch, host)
    invoke_tool = AsyncMock()
    monkeypatch.setattr(host, "_execute_tool_call", invoke_tool)
    control = null_run_control()
    control.cancel_token = EventCancelToken()
    late = "late withheld response"

    async def hold(bridge, **kwargs):
        started.set()
        try:
            await release.wait()
        finally:
            closed.set()
        return ProviderResponse(content=late, tool_calls=[] if fallback else [ProviderToolCall("a", "agent", {})])

    async def tool_stream(bridge, **kwargs):
        return ToolStreamResult(provider_response=await hold(bridge, **kwargs), has_tool_calls=True)

    async def plain_stream(bridge, **kwargs):
        yield LLMStreamEvent(kind="text_delta", text=(await hold(bridge, **kwargs)).content)

    monkeypatch.setattr(LLMProviderBridge, "chat_with_tools", hold)
    monkeypatch.setattr(LLMProviderBridge, "chat_response", hold)
    monkeypatch.setattr(LLMProviderBridge, "chat_with_tools_stream", tool_stream)
    monkeypatch.setattr(LLMProviderBridge, "chat_response_stream", plain_stream)
    sink = AsyncMock()
    async with task_execution_budget_scope(max_llm_calls=1 if fallback else 30), stream_scope(sink if stream else None):
        pending = asyncio.create_task(run_agent(
            host, turn=UserTurnInput(text="check"), selected_tools=[], user_id="test",
            system_prompt="task", control=control, max_iterations=1,
        ))
        try:
            await asyncio.wait_for(started.wait(), 3)
            if retract:
                control.retract_signal.request()
            else:
                control.cancel_token.cancel()
            done, _ = await asyncio.wait({pending}, timeout=0.5)
            assert done and closed.is_set()
            result = await pending
            assert result.status == ("retracted" if retract else "cancelled")
            assert result.content == "" and late not in str(result.to_dict())
            assert result.stop_reason == result.status
            assert not result.resumable
            assert late not in str(sink.await_args_list)
            invoke_tool.assert_not_awaited()
        finally:
            release.set()
            await asyncio.wait_for(pending, 3)
