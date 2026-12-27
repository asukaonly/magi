"""Controlled differential runs through the production execution loop."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.task_budget import reserve_task_llm_calls, task_execution_budget_scope
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderToolCall
from magi.llm.provider_bridge.models import ProviderUsage
from magi.tools.schema import ToolResult


class _Reads:
    def __init__(self, case: str) -> None:
        self.case = case
        self.reads: list[str] = []

    def list_tools(self, **kwargs):
        return ["file_read"]

    def is_skill(self, name):
        return False

    def get_tool_info(self, name):
        if name == "file_read":
            return {"name": name, "description": "Read", "parameters": []}

    def get_tool(self, name):
        return SimpleNamespace(get_schema=lambda: SimpleNamespace(
            name=name, effect_class="read_only", effect_replay_policy="read_only",
            dangerous=False, requires_auth=False, metadata={},
        ))

    async def execute(self, name, arguments, context):
        self.reads.append(arguments["path"])
        if self.case == "same_reason" and len(self.reads) <= 2:
            return ToolResult(success=False, error_code="NOT_FOUND", error="Object missing")
        if self.case == "distinct_errors" and len(self.reads) <= 3:
            return ToolResult(success=False, error_code="NOT_FOUND", error=f"Missing id{len(self.reads)}")
        return ToolResult(success=True, data={"result_preview": "private-finding"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case,cap,steps,used,target,batch,expected",
    [
        ("default", 30, 30, 0, 32, 1, (29, 1, 29)),
        ("step_only", 30, 100, 0, 32, 1, (29, 1, 29)),
        ("root_only", 100, 30, 0, 32, 1, (30, 1, 30)),
        ("both", 100, 100, 0, 32, 1, (33, 0, 32)),
        ("short", 30, 30, 0, 4, 1, (5, 0, 4)),
        ("precharged", 30, 30, 12, 32, 1, (17, 1, 17)),
        ("last_slot", 30, 30, 29, 32, 1, (0, 1, 0)),
        ("blank", 30, 30, 0, 32, 1, (29, 1, 28)),
        ("parallel", 30, 30, 0, 32, 4, (9, 0, 32)),
        ("stuck", 30, 30, 0, 32, 1, (29, 1, 29)),
        ("same_reason", 30, 30, 0, 4, 1, (5, 0, 4)),
        ("distinct_errors", 30, 30, 0, 4, 1, (3, 0, 3)),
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
            args = {"path": "private-path-fixed" if case == "stuck" else f"private-path-{key}"}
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
    assert len(attempts) == last["branch_attempts"] == len(dispatches)
    progress = records("tool_progress")
    assert sum(row["observations"] for row in progress) == len(reads)
    assert last["branch_tool_results"] == len(reads)
    assert last["branch_tool_batches"] == len(progress)
    assert last["branch_retries"] == sum(row["attempt"] > 1 for row in attempts)
    if case == "stuck":
        assert [row["unchanged"] for row in progress] == list(range(len(reads)))
    elif case == "distinct_errors":
        assert all(row["unchanged"] == 0 for row in progress)
    assert last["root_charged"] == budget.llm_calls == used + len(attempts)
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
    if case == "same_reason":
        assert registry.reads == [f"private-path-{index}" for index in range(1, 5)]
        assert outcome.delivery_status == "completed"
    if case == "blank":
        assert attempts[1]["attempt"] == 2 and attempts[1]["retry_reason"] == "blank_chat_retry"
        assert attempts[0]["decision_id"] == attempts[1]["decision_id"]
    if expected[1]:
        assert last["stop_reason"] == ("max_iterations_reached" if case == "root_only" else "task_budget_finalization")
        assert outcome.delivery_status == last["delivery_status"] == "partial"
    if case == "short":
        assert attempts[-1]["usage_available"] and attempts[-1]["input_tokens"] == 5
        assert last["branch_released"] == 1 and last["delivery_status"] == "completed"
