"""Controlled differential runs through the production execution loop."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from agent.agent_run_helpers import StubToolNames

from magi.agent.execution.checkpoint import AgentRunCheckpoint
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.function_calling.step_models import FunctionCallingStepOutcome
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.task_budget import reserve_task_llm_calls, task_execution_budget_scope
from magi.runtime_trace.ids import model_span_id
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import DetachSignal, RunInputInbox, RunInputMessage, null_run_control
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderToolCall
from magi.llm.provider_bridge.models import ProviderUsage
from magi_plugin_sdk.tools import ToolResult


class _Reads(StubToolNames):
    def __init__(self, case: str) -> None:
        self.case = case
        self.reads: list[str] = []

    def list_tools(self, **kwargs):
        return ["file_read"]

    def is_skill(self, name):
        return False

    def get_tool_info(self, name):
        if name == "file_read":
            return {
                "name": name, "description": "Read",
                "input_schema": {"type": "object", "properties": {}, "required": []},
            }

    def get_tool(self, name):
        return SimpleNamespace(get_schema=lambda: SimpleNamespace(
            name=name, effect_class="read_only", effect_replay_policy="read_only",
            dangerous=False, requires_auth=False, metadata={},
        ))

    async def execute(self, dispatch, arguments, context):
        self.reads.append(arguments["path"])
        if self.case in {"poll", "slow_poll"} and len(self.reads) < (6 if self.case == "poll" else 20):
            return ToolResult(success=True, data={"status": "pending", "retryable": True})
        if self.case == "timeout":
            return ToolResult(success=False, error_code="TIMEOUT", error="Temporarily unavailable")
        if self.case == "diagnostics":
            return ToolResult(
                success=True, data={"request_id": str(len(self.reads))},
                model_text=json.dumps({"latency_ms": len(self.reads)}),
            )
        if self.case == "versions":
            return ToolResult(success=True, data={"version": len(self.reads)})
        if self.case == "reindex" and len(self.reads) == 1:
            return ToolResult(success=False, error_code="NOT_FOUND", error="Stale index")
        if self.case == "same_reason" and len(self.reads) <= 2:
            return ToolResult(success=False, error_code="NOT_FOUND", error="Object missing")
        if self.case == "distinct_errors" and len(self.reads) <= 3:
            return ToolResult(success=False, error_code="NOT_FOUND", error=f"Missing id{len(self.reads)}")
        return ToolResult(success=True, data={"result_preview": "private-finding"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,cap,steps,used,target,batch,expected",
    [
        ("interactive", 60, None, 0, 42, 1, (43, 0, 42)),
        ("pinned_root", 30, None, 0, 32, 1, (29, 1, 29)),
        ("default", 30, 30, 0, 32, 1, (29, 1, 29)),
        ("step_only", 30, 100, 0, 32, 1, (29, 1, 29)),
        ("root_only", 100, 30, 0, 32, 1, (30, 1, 30)),
        ("both", 100, 100, 0, 32, 1, (33, 0, 32)),
        ("short", 30, 30, 0, 4, 1, (5, 0, 4)),
        ("precharged", 30, 30, 12, 32, 1, (17, 1, 17)),
        ("last_slot", 30, 30, 29, 32, 1, (0, 1, 0)),
        ("blank", 30, 30, 0, 32, 1, (29, 1, 28)),
        ("parallel", 30, 30, 0, 32, 4, (9, 0, 32)),
        ("stuck", 30, 30, 0, 32, 1, (4, 1, 4)),
        ("diagnostics", 60, None, 0, 62, 1, (4, 1, 4)),
        ("cycle", 30, 30, 0, 32, 1, (5, 1, 5)),
        ("poll", 30, 30, 0, 6, 1, (7, 0, 6)),
        ("slow_poll", 30, None, 0, 20, 1, (21, 0, 20)),
        ("timeout", 30, 30, 0, 32, 1, (7, 1, 7)),
        ("versions", 30, 30, 0, 12, 1, (13, 0, 12)),
        ("reindex", 30, 30, 0, 3, 1, (4, 0, 3)),
        ("same_reason", 30, 30, 0, 4, 1, (5, 0, 4)),
        ("distinct_errors", 30, 30, 0, 4, 1, (5, 0, 4)),
        ("exhausted", 30, 30, 30, 32, 1, (0, 0, 0)),
    ],
)
async def test_meter_reconstructs_budget_without_private_data(
    monkeypatch, case, cap, steps, used, target, batch, expected,
) -> None:
    events, dispatches = [], []
    registry = _Reads(case)
    model = ResolvedModel(
        SimpleNamespace(model_name="stub", provider_name="test"),
        ModelContextProfile("test", "stub", 128_000, 1024),
    )
    host = FunctionCallingOrchestrator(
        registry, active_model_provider=lambda: model, permission_gateway=AllowAllPermissionGateway(),
        runtime_trace_store=SimpleNamespace(
            insert_run_manifest=AsyncMock(), append_run_event=AsyncMock(side_effect=events.append),
        ),
    )

    async def decide(_bridge, **kwargs):
        dispatches.append(kwargs["event_context"])
        if case == "blank" and len(dispatches) == 1:
            return ProviderResponse(content="", metadata={"blank_chat_stop": True, "finish_reason": "stop"})
        if len(registry.reads) >= target:
            return ProviderResponse(content="private-answer", usage=ProviderUsage(prompt_tokens=5, completion_tokens=2))
        calls, raw = [], []
        for index in range(batch):
            key = len(dispatches) * batch + index
            path = key
            if case in {"stuck", "diagnostics", "poll", "slow_poll", "timeout", "versions"}:
                path = 1
            elif case in {"cycle", "reindex"}:
                path = key % 2
            args = {"path": f"private-path-{path}"}
            call = ProviderToolCall(f"c{key}", "file_read", args)
            calls.append(call)
            raw.append({"id": call.id, "type": "function", "function": {
                "name": call.name, "arguments": json.dumps(args),
            }})
        return ProviderResponse(tool_calls=calls, assistant_message={
            "role": "assistant", "content": "", "tool_calls": raw,
        })

    async def finish(_bridge, **kwargs):
        dispatches.append(kwargs["event_context"])
        return ProviderResponse(content="private-answer")

    monkeypatch.setattr(LLMProviderBridge, "chat_with_tools", decide)
    monkeypatch.setattr(LLMProviderBridge, "chat_response", finish)
    request = AgentRunRequest(
        turn=UserTurnInput(text="private-input"), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=["file_read"], user_id="test", max_iterations=steps, run_revision=7,
    )
    async with task_execution_budget_scope(max_llm_calls=cap) as budget:
        if used:
            await reserve_task_llm_calls(used)
        outcome = await host.run(request)

    def records(kind):
        return [event["payload"] for event in events if event["event_type"] == kind]

    attempts, reads = records("model_attempt"), records("tool_result")
    first, last = events[0]["payload"], events[-1]["payload"]
    assert (first["root_call_limit"], first["step_limit"], first["root_charged"]) == (cap, steps, used)
    assert first["effective_step_limit"] == min(steps or 2 * cap, 2 * cap)
    assert len(attempts) == last["branch_attempts"] == len(dispatches)
    progress = records("tool_progress")
    assert sum(row["observations"] for row in progress) == len(reads)
    assert last["branch_tool_results"] == len(reads)
    assert last["branch_tool_batches"] == len(progress)
    assert last["branch_retries"] == sum(row["attempt"] > 1 for row in attempts)
    if case in {"stuck", "diagnostics"}:
        assert [row["unchanged"] for row in progress] == list(range(len(reads)))
    elif case == "distinct_errors":
        assert all(row["unchanged"] == 0 for row in progress)
    assert last["root_charged"] == budget.llm_calls == used + len(attempts)
    assert outcome.receipt()["call_usage"] == {"charged": budget.llm_calls, "limit": cap}
    assert not last["branch_reserved"]
    assert len({row["request_id"] for row in attempts}) == len(attempts)
    assert [row["request_id"] for row in attempts] == [call["request_id"] for call in dispatches]
    assert all(row["root_id"] == budget.trace_id and row["branch_id"] == request.run_id for row in attempts)
    assert all(row["instruction_version"] == 7 for row in attempts)
    assert not any(row["usage_available"] for row in attempts[:-1])
    normal = sum(row["call_reason"] == "tool_decision" for row in attempts)
    assert (normal, len(attempts) - normal, len(reads)) == expected
    assert len({row["call_digest"] for row in reads}) == len(set(registry.reads))
    assert "private-" not in json.dumps(events)
    assert last["stop_reason"] == outcome.stop_reason
    if case == "slow_poll":
        assert [r["unchanged"] for r in progress if r["response"] == "poll"] == [9, 18]
        assert outcome.succeeded
    if case == "same_reason":
        assert registry.reads == [f"private-path-{index}" for index in range(1, 5)]
        assert outcome.delivery_status == "completed"
    outputs = [row["llm_trace"]["span_id"] for row in records("model_output")]
    assert len(set(outputs)) == len(outputs) and None not in outputs
    assert set(outputs).issubset({model_span_id(item) for item in dispatches})
    if case == "blank":
        assert outputs[0] == model_span_id(dispatches[1]) != model_span_id(dispatches[0])
        assert attempts[1]["attempt"] == 2 and attempts[1]["retry_reason"] == "blank_chat_retry"
        assert attempts[0]["decision_id"] == attempts[1]["decision_id"]
    if expected[1]:
        if case in {"stuck", "diagnostics", "cycle", "timeout"}:
            assert last["stop_reason"] == "no_tool_progress"
            assert [r["response"] for r in progress].count("redirect") == 1
        else:
            assert last["stop_reason"] == ("max_iterations_reached" if case == "root_only" else "task_budget_finalization")
        assert outcome.delivery_status == last["delivery_status"] == "partial"
    if case == "exhausted":
        assert outcome.status == "failed" and outcome.delivery_status == "none"
        assert outcome.stop_reason == "task_budget_exhausted"
        assert outcome.failure_reason == "TASK_BUDGET_EXCEEDED" and not outcome.content
    if case == "short":
        assert attempts[-1]["usage_available"] and attempts[-1]["input_tokens"] == 5
        assert last["branch_released"] == 1 and last["delivery_status"] == "completed"

@pytest.mark.asyncio
@pytest.mark.parametrize("intervention", ["handoff", "steer", "new_target", "exhausted"])
async def test_stalled_decisions_keep_one_recovery_across_handoff_and_respect_steering(monkeypatch, intervention):
    control = null_run_control()
    control.detach_signal = DetachSignal()
    control.input_queue = RunInputInbox()

    class Reads(_Reads):
        async def execute(self, dispatch, arguments, context):
            result = await super().execute(dispatch, arguments, context)
            if len(self.reads) == 3 and intervention in {"handoff", "exhausted"}:
                control.detach_signal.request()
            if len(self.reads) == 4 and intervention == "steer":
                await control.input_queue.push(RunInputMessage(content="Read the new document instead"))
            return result

    registry = Reads("stuck")
    model = ResolvedModel(
        SimpleNamespace(model_name="stub", provider_name="test"),
        ModelContextProfile("test", "stub", 128_000, 1024),
    )
    host = FunctionCallingOrchestrator(
        registry, active_model_provider=lambda: model, permission_gateway=AllowAllPermissionGateway(),
    )

    async def decide(_bridge, **kwargs):
        n = len(registry.reads)
        if n == 3:
            assert "previously checked targets" in str(kwargs["messages"])
        if "new" in registry.reads:
            return ProviderResponse(content="recovered")
        change = n == 3 and intervention == "new_target" or n == 4 and intervention == "steer"
        path = "new" if change else "same"
        call = ProviderToolCall(str(n), "file_read", {"path": path})
        return ProviderResponse(tool_calls=[call], assistant_message={
            "role": "assistant", "content": "", "tool_calls": [{
                "id": str(n), "type": "function", "function": {
                    "name": "file_read", "arguments": json.dumps({"path": path}),
                },
            }],
        })

    async def finish(_bridge, **kwargs):
        return ProviderResponse(content="partial")

    monkeypatch.setattr(LLMProviderBridge, "chat_with_tools", decide)
    monkeypatch.setattr(LLMProviderBridge, "chat_response", finish)
    request = AgentRunRequest(
        turn=UserTurnInput(text="Check the document"), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=["file_read"], user_id="test", run_revision=1, control=control,
    )
    async with task_execution_budget_scope(max_llm_calls=12) as budget:
        outcome = await host.run(request)
        if intervention in {"handoff", "exhausted"}:
            assert outcome.resumable and outcome.snapshot is not None
            checkpoint = AgentRunCheckpoint.from_dict(json.loads(json.dumps(outcome.snapshot.to_dict())))
            assert checkpoint.tool_progress.response == "redirect"
            if intervention == "exhausted":
                await reserve_task_llm_calls(12 - budget.llm_calls)
                dispatch = AsyncMock(side_effect=AssertionError("No quota left"))
                monkeypatch.setattr(LLMProviderBridge, "chat_with_tools", dispatch)
                monkeypatch.setattr(LLMProviderBridge, "chat_response", dispatch)
                outcome = await host.run(replace(request, control=null_run_control(), checkpoint=checkpoint))
                assert outcome.stop_reason == "task_budget_exhausted" and outcome.partially_delivered
                assert "3" in outcome.content and "private" not in outcome.content
                assert budget.llm_calls == 12 and registry.reads == ["same"] * 3
                dispatch.assert_not_awaited()
                return
            outcome = await host.run(replace(request, control=null_run_control(), checkpoint=checkpoint))
            assert outcome.stop_reason == "no_tool_progress"
            assert outcome.delivery_status == "partial"
            assert registry.reads == ["same"] * 4
        else:
            assert outcome.content == "recovered"
            assert outcome.delivery_status == "completed"
            assert registry.reads[-1] == "new"

@pytest.mark.asyncio
async def test_safety_fence_stops_an_uncharged_step_that_does_not_advance_the_index(monkeypatch):
    model = ResolvedModel(
        SimpleNamespace(model_name="stub", provider_name="test"),
        ModelContextProfile("test", "stub", 128_000, 1024),
    )
    host = FunctionCallingOrchestrator(
        _Reads("idle"), active_model_provider=lambda: model, permission_gateway=AllowAllPermissionGateway(),
    )
    calls = 0

    async def unmetered(**kwargs):
        nonlocal calls
        calls += 1
        assert calls <= 6
        return FunctionCallingStepOutcome(status="aborted", iteration=0)

    async def finish(_bridge, **kwargs):
        return ProviderResponse(content="No work confirmed")

    monkeypatch.setattr(host._loop_runner, "_execute_step", unmetered)
    monkeypatch.setattr(LLMProviderBridge, "chat_response", finish)
    request = AgentRunRequest(
        turn=UserTurnInput(text="probe"), user_id="user", system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=["file_read"],
    )
    async with task_execution_budget_scope(max_llm_calls=3) as budget:
        outcome = await host.run(request)
        assert calls == 6
        assert budget.llm_calls == 1
        assert outcome.stop_reason == "loop_safety_limit"
        assert outcome.delivery_status == "partial"
