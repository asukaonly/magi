"""Parent corrections must survive later child status, completion and recovery."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from _shared.run_inputs import scripted_control
from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import RunInputMessage
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderToolCall
from magi.tools.registry import ToolRegistry

from magi.agent.execution.function_calling.types import ToolCallResult
from magi.agent.runtime_tools import AgentTool

FIRST = "Use the December report only."
SECOND = "Keep it as a draft."


async def test_corrections_while_child_runs_reach_parent_without_upgrading_child_results(tmp_path):
    control, inputs = scripted_control()
    registry = ToolRegistry()
    registry.register(AgentTool)
    resolved = ResolvedModel(
        SimpleNamespace(model_name="stub", provider_name="test"),
        ModelContextProfile("test", "stub", 128_000, 1024),
    )
    events, observations = [], []
    host = FunctionCallingOrchestrator(
        registry, active_model_provider=lambda: resolved, permission_gateway=AllowAllPermissionGateway(),
        runtime_trace_store=AsyncMock(append_run_event=AsyncMock(side_effect=events.append)),
    )

    async def execute(**kwargs):
        call = kwargs["tool_call"]
        launching = call.arguments["action"] == "launch"
        if launching:
            for i, text in enumerate((FIRST, SECOND)):
                inputs.append(RunInputMessage(content=text, metadata={"turn_id": f"extra{i}"}))
        return ToolCallResult(
            tool_call_id=call.id, tool_name="agent", success=True,
            data={"worker_id": "worker_demo", "child_run_id": "kid", "parent_run_id": "parent",
                  "status": "running" if launching else "completed", "preset": "read_only",
                  "result": None if launching else {"summary": "Original scope only."}},
        )

    async def provider(_, **kwargs):
        observations.append(json.loads(json.dumps(kwargs["messages"])))
        if len(observations) > 2:
            return ProviderResponse(content="Review needed.")
        args = (
            {"action": "launch", "description": "Review", "prompt": "Read the report", "preset": "read_only"}
            if len(observations) == 1 else {"action": "await", "worker_id": "worker_demo"}
        )
        call = {"id": args["action"], "type": "function",
                "function": {"name": "agent", "arguments": json.dumps(args)}}
        return ProviderResponse(
            tool_calls=[ProviderToolCall(call["id"], "agent", args)],
            assistant_message={"role": "assistant", "content": "", "tool_calls": [call]},
        )

    with patch.object(LLMProviderBridge, "chat_with_tools", provider), patch.object(
        host, "_execute_tool_call", execute,
    ):
        outcome = await host.run(AgentRunRequest(
            turn=UserTurnInput(text="Review the report"), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=["agent"], user_id="test", control=control, session_id="session",
            execution_workspace=str(tmp_path), run_id="parent", run_revision=7, turn_id="first",
        ))
    assert len(observations) == 3 and outcome.status == "completed"
    after_launch = str(observations[1])
    assert after_launch.count(FIRST) == after_launch.count(SECOND) == 1
    assert "unapplied" in after_launch and "worker_demo" in after_launch
    receipt = next(row for row in observations[2] if row.get("tool_call_id") == "await")
    assert '"assigned_instruction_version":7' in receipt["content"]
    assert '"parent_instruction_version":9' in receipt["content"]
    assert '"requires_review":true' in receipt["content"]
    assert "latest constraints" in receipt["content"]
    child_events = [row["payload"] for row in events if row["event_type"].startswith("child_")]
    assert [row["assigned_instruction_version"] for row in child_events] == [7, 7]
    assert child_events[-1]["parent_instruction_version"] == 9
    assert FIRST not in str(child_events) and SECOND not in str(child_events)

async def test_parallel_receipts_survive_resume_and_do_not_borrow_a_later_assignment():
    from dataclasses import replace

    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.evidence import ToolExecutionEvidence
    from magi.agent.execution.function_calling.child_instructions import with_instruction_coverage
    from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
    from magi.agent.execution.reasoning import ReasoningState
    from magi.agent.execution.tool_context_formatters import compact_agent_tool_data

    host = FunctionCallingOrchestrator(
        ToolRegistry(), llm_adapter=SimpleNamespace(model_name="test", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    runner = FunctionCallingLoopRunner(host)
    request = AgentRunRequest(
        turn=UserTurnInput(text="Draft only"), selected_tools=[], user_id="owner",
        session_id="s", turn_id="original", run_revision=5, system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
    )
    state = runner._build_initial_state(request)
    state.reasoning_state = ReasoningState.start(state.reasoning_policy)

    def child(key):
        return {"worker_id": key, "child_run_id": key, "status": "completed",
                "result": {"assigned_instruction_version": 99}}

    def launch(data):
        return ToolExecutionEvidence(
            "agent", True, "stateful", "reconcilable",
            result=with_instruction_coverage(
                data, state.tool_evidence, launching=True, version=state.instructions.version,
            ),
        )

    state.tool_evidence.append(launch({"children": [child("one"), child("two")]}))
    control, inputs = scripted_control()
    inputs.append(RunInputMessage(content=SECOND))
    await runner._poll_control_boundary(state, control, request)
    state.tool_evidence.append(launch(child("new")))
    snapshot = host._build_checkpoint(state, reason="suspend", note="")
    checkpoint = AgentRunCheckpoint.from_dict(json.loads(json.dumps(snapshot.to_dict())))
    resumed = runner._build_initial_state(replace(request, run_revision=12, checkpoint=checkpoint))
    assert resumed.instructions.version == 6
    assert str(resumed.messages).count(SECOND) == 1
    assert str(resumed.messages).count("unapplied") == 1
    results = with_instruction_coverage(
        {"children": [child(k) for k in ("new", "two", "one", "untracked")]},
        resumed.tool_evidence, launching=False, version=resumed.instructions.version,
    )
    compact = compact_agent_tool_data(results, max_items=4)["children"]
    assert [row["assigned_instruction_version"] for row in compact] == [6, 5, 5, None]
    assert [row["requires_review"] for row in compact] == [False, True, True, True]
    assert "use_result" not in compact[0] and "unknown" in compact[-1]["use_result"]
    replay = with_instruction_coverage(child("one"), resumed.tool_evidence, launching=True, version=6)
    assert replay["assigned_instruction_version"] == 5 and replay["requires_review"]
