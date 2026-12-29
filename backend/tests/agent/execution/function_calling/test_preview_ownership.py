"""Exercise nested runs under the same foreground stream context."""

import asyncio

import pytest

from magi.agent.execution.function_calling import AgentRunRequest, ExecutionOutcome, FunctionCallingOrchestrator
from magi.agent.turn_input import UserTurnInput
from magi.llm.streaming_events import LLMStreamEvent, emit_stream_event, stream_scope
from magi.tools.registry import ToolRegistry


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preset,parent_id",
    [("skill", None), ("background", None), ("scheduled", None), ("batch", None), ("chat", "parent")],
)
async def test_nested_run_does_not_own_preview_even_after_failure(monkeypatch, preset, parent_id):
    shown = []

    async def collect(event):
        shown.append((event.kind, event.text))

    async def run(request, *, control):
        await emit_stream_event(LLMStreamEvent(kind="text_reset"))
        await emit_stream_event(LLMStreamEvent(kind="status_update", text=request.turn.text))
        await emit_stream_event(LLMStreamEvent(kind="done"))
        if request.turn.text == "nested":
            raise RuntimeError("nested failure")
        return ExecutionOutcome(status="completed", delivery_status="completed", content="ok")

    host = FunctionCallingOrchestrator(tool_registry=ToolRegistry())
    monkeypatch.setattr(host._loop_runner, "run", run)
    nested = AgentRunRequest.headless(
        turn=UserTurnInput(text="nested"), selected_tools=[], user_id="owner",
        execution_preset=preset, parent_run_id=parent_id,
    )
    root = AgentRunRequest.headless(
        turn=UserTurnInput(text="root"), selected_tools=[], user_id="owner", execution_preset="chat",
    )
    async with stream_scope(collect):
        with pytest.raises(RuntimeError, match="nested failure"):
            await asyncio.create_task(host.run(nested))
        await host.run(root)
    assert shown == [("text_reset", None), ("status_update", "root"), ("done", None)]
