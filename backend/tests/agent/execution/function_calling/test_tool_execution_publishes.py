from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution import tool_invocation_service
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.function_calling.step_models import FunctionCallingStepState, StepExecutionContext
from magi.agent.execution.function_calling.tool_batch_journal import FunctionCallingToolBatchJournal, ToolExecutionRecord
from magi_plugin_sdk.hooks import HookDecision
from magi.events.domain_payloads import SpanCompleted
from magi.events.events import EventTypes
from magi.events.tracing import drain_pending
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.tools import Tool, ToolParameter, ToolResult, ToolSchema


class _EchoTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="echo",
            description="Return the supplied text",
            category="test",
            parameters=[ToolParameter(name="text", type="string", description="Text to return")],
            effect_class="read_only", effect_replay_policy="read_only",
        )

    async def execute(self, parameters, context) -> ToolResult:
        return ToolResult(success=True, data=parameters["text"])


@pytest.fixture
def runtime(monkeypatch, runtime_paths_with_schema):
    from magi.agent.background import BackgroundTaskStore

    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    registry.register(_EchoTool)
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=registry,
        permission_gateway=AllowAllPermissionGateway(),
    )
    bus = Mock(publish=AsyncMock(return_value=True))
    monkeypatch.setattr("magi.events.tracing._resolve_event_bus", lambda: bus)
    return orchestrator, bus


async def _execute(orchestrator, *, call_id: str, text: str):
    return await orchestrator._execute_tool_call(
        tool_call=ToolCall(id=call_id, name="echo", arguments={"text": text}),
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
        execution_preset="chat",
        execution_agent_id="chat:user-1",
        execution_workspace=None,
        run_id="run-1",
    )


@pytest.mark.asyncio
async def test_function_calling_path_publishes_via_service(runtime):
    orchestrator, bus = runtime

    result = await _execute(orchestrator, call_id="call-1", text="first result")
    await drain_pending()

    assert result.success is True
    assert result.data == "first result"
    assert result.tool_call_id == "call-1"
    assert result.tool_name == "echo"
    bus.publish.assert_awaited_once()
    event = bus.publish.await_args.args[0]
    assert event.type == EventTypes.SPAN_COMPLETED
    assert isinstance(event.data, SpanCompleted)
    assert event.data.node_type == "tool_invocation"
    assert event.data.attributes["tool_category"] == "external_tool"
    assert event.data.attributes["tool_name"] == "echo"
    assert event.data.status == "ok"
    assert event.data.trace_id == "trace:turn-1"
    assert event.data.turn_id == "turn-1"


@pytest.mark.asyncio
async def test_function_calling_host_caches_service(runtime, monkeypatch):
    orchestrator, bus = runtime
    factory = Mock(wraps=tool_invocation_service.get_tool_invocation_service)
    monkeypatch.setattr(tool_invocation_service, "get_tool_invocation_service", factory)

    first = await _execute(orchestrator, call_id="call-1", text="first result")
    second = await _execute(orchestrator, call_id="call-2", text="second result")
    await drain_pending()

    assert first.success is True
    assert second.success is True
    assert (first.tool_call_id, first.data) == ("call-1", "first result")
    assert (second.tool_call_id, second.data) == ("call-2", "second result")
    factory.assert_called_once_with(orchestrator.tool_registry)
    assert bus.publish.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("initial_action,final_action,expected_effect", [
    ("list", "set", "local_write"), ("set", "list", "read_only"),
])
async def test_tool_evidence_uses_authorized_action_after_hooks(
    runtime, monkeypatch, initial_action, final_action, expected_effect,
):
    orchestrator, _ = runtime
    tool = orchestrator.tool_registry.get_tool("echo")
    tool.schema.effect_class = "local_write"
    tool.schema.effect_replay_policy = "reconcilable"
    tool.schema.metadata["read_only_actions"] = ["list"]
    tool.schema.parameters.append(ToolParameter(
        name="action", type="string", description="Operation", enum=["list", "set"],
    ))
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        return_value=HookDecision.modify(arguments={"text": "result", "action": final_action}),
    ))
    call = ToolCall(id="call", name="echo", arguments={"text": "result", "action": initial_action})
    result = await orchestrator._execute_tool_call(
        tool_call=call, user_id="user-1", session_id="session-1", turn_id="turn-1",
        execution_preset="chat", execution_agent_id="chat:user-1", execution_workspace=None, run_id="run-1",
    )
    assert result.success
    assert result.effect_metadata.effect_class.value == expected_effect
    state = FunctionCallingStepState(messages=[], effective_system_prompt="system", tools=[])
    await FunctionCallingToolBatchJournal(orchestrator).record_execution(
        state=state, record=ToolExecutionRecord(tool_call=call, result=result, fingerprint="call"),
        ctx=StepExecutionContext(
            user_message="test", user_id="user-1", session_id="session-1", turn_id="turn-1",
            run_id="run-1", run_revision=0, execution_preset="chat", execution_agent_id="chat:user-1",
            execution_workspace=None,
        ), iteration=1,
    )
    assert state.tool_evidence[0].effect_class == expected_effect
    await drain_pending()


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["admission", "during", "settling"])
async def test_stop_records_only_dispatched_effects(runtime, runtime_paths_with_schema, monkeypatch, when):
    import asyncio

    from magi.agent.background import BackgroundTaskStore
    from magi.agent.execution.function_calling.step_tool_batch import FunctionCallingToolBatchExecutor
    from magi.agent.execution.function_calling.run_journal import FunctionCallingRunJournal
    from magi.agent.execution.function_calling.types import ExecutionOutcome
    from magi.agent.execution.journal import AgentRunJournal
    from magi.control.run_control import null_run_control

    host, _ = runtime
    ledger = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    host.tool_registry.bind_tool_effect_ledger(ledger)
    tool = host.tool_registry.get_tool("echo")
    tool.schema.effect_class = "external_write"
    tool.schema.effect_replay_policy = "non_idempotent"
    control = null_run_control()
    started = asyncio.Event()
    dispatched = []
    secret = "private-result"
    original_begin = ledger.begin_tool_effect
    original_finish = ledger.finish_tool_effect

    async def begin(*args, **kwargs):
        result = await original_begin(*args, **kwargs)
        if when == "admission":
            control.retract_signal.request()
        return result

    async def finish(*args, **kwargs):
        if when == "settling":
            control.retract_signal.request()
            await asyncio.sleep(0)
        return await original_finish(*args, **kwargs)

    async def execute(parameters, context):
        dispatched.append(parameters["text"])
        if when == "during":
            started.set()
            await asyncio.Event().wait()
        return ToolResult(success=True, data=secret)

    monkeypatch.setattr(ledger, "begin_tool_effect", begin)
    monkeypatch.setattr(ledger, "finish_tool_effect", finish)
    monkeypatch.setattr(tool, "execute", execute)
    monkeypatch.setattr(host, "_complete_iteration_trace", AsyncMock())
    state = FunctionCallingStepState(
        messages=[], effective_system_prompt="system",
        selected_tool_names=["echo"], tools=host._build_tools_parameter(["echo"]),
    )
    state.journal = AgentRunJournal(run_id="run-1", user_id="user-1", session_id="session-1", turn_id="turn-1")
    batch = FunctionCallingToolBatchExecutor(host)
    execution = asyncio.create_task(batch._execute_tool_batch(
        state=state, iteration=1, iteration_started_at_ms=None, cancel_token=control.abort_token,
        tool_calls=[ToolCall(id=str(i), name="echo", arguments={"text": str(i)}) for i in range(2)],
        ctx=StepExecutionContext(
            user_message="test", user_id="user-1", session_id="session-1", turn_id="turn-1",
            run_id="run-1", run_revision=0, execution_preset="chat", execution_agent_id="chat:user-1",
            execution_workspace=None,
        ),
    ))
    if when == "during":
        await asyncio.wait_for(started.wait(), 3)
        control.retract_signal.request()
    _, terminal = await asyncio.wait_for(execution, 3)
    assert terminal.status == "cancelled"
    assert dispatched == ([] if when == "admission" else ["0"])
    assert len(state.tool_evidence) == len(dispatched)
    assert state.messages == []
    final = await FunctionCallingRunJournal(host).record_terminal(
        state, ExecutionOutcome(status="retracted", content=""),
    )
    assert final.delivery_status == {"admission": "none", "during": "uncertain", "settling": "partial"}[when]
    assert final.effects.applied == int(when == "settling")
    assert final.effects.uncertain == int(when == "during")
    assert not final.succeeded
    for item in state.tool_evidence:
        assert type(item).from_dict(item.to_dict()).effect_state is item.effect_state
    assert secret not in repr(state.journal.events) + repr(state.tool_evidence)
    await drain_pending()
    if when == "during":
        replay = await _execute(host, call_id="again", text="0")
        assert replay.error_code == "TOOL_EFFECT_UNCERTAIN"
        assert dispatched == ["0"]


@pytest.mark.asyncio
async def test_todo_proof_is_host_owned_and_cannot_be_supplied_by_model(runtime, monkeypatch, tmp_path):
    from magi.agent.execution.plan_evidence import PlanEvidence
    from magi.agent.execution.evidence import ToolExecutionEvidence
    from magi.control.session_store import ControlSessionStore
    from magi.control.tools.todo_write_tool import TodoWriteTool

    plans = ControlSessionStore()
    await plans.initialize()
    monkeypatch.setattr("magi.control.tools.todo_write_tool.resolve_control_session_store", lambda: plans)
    host, _ = runtime
    host.tool_registry.register(TodoWriteTool)
    from magi.tools.builtin.file_read_tool import FileReadTool

    host.tool_registry.register(FileReadTool)
    reads = []
    for name in ("A.txt", "B.txt"):
        (tmp_path / name).write_text(name)
        result = await host._execute_tool_call(
            tool_call=ToolCall(id=name, name="file_read", arguments={"path": name}),
            user_id="user-1", session_id="session-1", turn_id="turn-1", execution_preset="chat",
            execution_agent_id="chat:user-1", execution_workspace=str(tmp_path), run_id="run-1",
        )
        assert result.success and result.action_receipts[0].confirmed
        reads.append(ToolExecutionEvidence(
            "file_read", True, "read_only", "read_only", tool_call_id=name, result=result.data,
            action_receipts=result.action_receipts,
        ))
    settled = PlanEvidence.for_dispatch(reads, "Read A.txt")

    async def call(ref):
        return await host._execute_tool_call(
            tool_call=ToolCall(id=f"close-{ref}", name="todo_write", arguments={
                "expected_version": 0, "required": True,
                "items": [{"status": "completed", "content": "Read A.txt", "evidence_refs": [ref]}],
            }),
            user_id="user-1", session_id="session-1", turn_id="turn-1", execution_preset="chat",
            execution_agent_id="chat:user-1", execution_workspace=None, run_id="run-1", plan_evidence=settled,
        )

    rejected = await call("made-up")
    assert not rejected.success and "evidence" in rejected.error
    assert plans.current_run_plan("session-1", run_id="run-1") is None
    unrelated = await call("B.txt")
    assert not unrelated.success and plans.current_run_plan("session-1", run_id="run-1") is None
    valid = await call("A.txt")
    assert valid.success, valid.error
    assert plans.current_run_plan("session-1", run_id="run-1").status.value == "completed"


@pytest.mark.asyncio
async def test_committed_failure_blocks_the_batch_and_checkpoint_replay(
    runtime, monkeypatch,
):
    import json
    from dataclasses import replace
    from types import SimpleNamespace

    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.completion_gate import CompletionGate
    from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
    from magi.agent.execution.function_calling.run_input import AgentRunRequest
    from magi.agent.execution.function_calling.step_tool_batch import FunctionCallingToolBatchExecutor
    from magi.agent.execution.reasoning import ReasoningState
    from magi.agent.turn_input import UserTurnInput
    from magi.control.run_control import null_run_control
    from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY

    original, _ = runtime
    host = FunctionCallingOrchestrator(
        original.tool_registry, llm_adapter=SimpleNamespace(model_name="test", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    tool = host.tool_registry.get_tool("echo")
    tool.schema.effect_class = "local_write"
    tool.schema.effect_replay_policy = "reconcilable"
    invoked = []

    async def execute(parameters, context):
        invoked.append(parameters["text"])
        return ToolResult(
            success=False, error="failure after publication", metadata={"effect_state": "committed"},
        )

    monkeypatch.setattr(tool, "execute", execute)
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(side_effect=AssertionError("Unexpected replay")))
    runner = FunctionCallingLoopRunner(host)
    request = AgentRunRequest(
        turn=UserTurnInput(text="Apply changes"), selected_tools=["echo"], user_id="owner",
        session_id="s", turn_id="t", system_prompt=f"Test\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
    )
    state = runner._build_initial_state(request)
    state.reasoning_state = ReasoningState.start(state.reasoning_policy)
    _, outcome = await FunctionCallingToolBatchExecutor(host)._execute_tool_batch(
        state=state, iteration=1, iteration_started_at_ms=None, cancel_token=null_run_control().abort_token,
        tool_calls=[ToolCall(id=str(i), name="echo", arguments={"text": str(i)}) for i in range(2)],
        ctx=StepExecutionContext(
            user_message="Apply changes", user_id="owner", session_id="s", turn_id="t",
            run_id=request.run_id, run_revision=0, execution_preset="chat", execution_agent_id="chat:owner",
            execution_workspace=None,
        ),
    )
    assert invoked == ["0"]
    assert outcome.status == "blocked" and outcome.failure_reason == "failed_after_commit"
    snapshot = host._build_checkpoint(state, reason="suspend", note="")
    checkpoint = AgentRunCheckpoint.from_dict(json.loads(json.dumps(snapshot.to_dict())))
    decision = CompletionGate().evaluate(
        policy=request.completion_policy, evidence=checkpoint.tool_evidence, repair_iterations=0,
    )
    assert not decision.repairable and decision.reason_code == "failed_after_commit"
    resumed = await host.run(replace(request, checkpoint=checkpoint))
    assert resumed.status == "blocked" and resumed.failure_reason == "failed_after_commit"
    assert resumed.effects.applied == 1 and not resumed.effects.uncertain
    assert resumed.content == outcome.content and "failure after publication" not in resumed.content
    assert invoked == ["0"]
    await drain_pending()


@pytest.mark.asyncio
@pytest.mark.parametrize("effect", ["unknown", "local_write", "external_write", "destructive"])
async def test_runtime_teardown_closes_every_write_path_but_leaves_reads_available(runtime, effect, monkeypatch):
    orchestrator, _ = runtime
    registry = orchestrator.tool_registry
    tool = registry.get_tool("echo")
    calls = AsyncMock(return_value=ToolResult(success=True, data="read"))
    monkeypatch.setattr(tool, "execute", calls)
    assert (await _execute(orchestrator, call_id="start", text="read")).success
    registry.unbind_tool_effect_ledger()
    assert (await _execute(orchestrator, call_id="read", text="read")).success
    tool.schema.effect_class = effect
    tool.schema.effect_replay_policy = "unknown"
    result = await _execute(orchestrator, call_id="write", text="do not publish")
    assert not result.success and result.error_code == "TOOL_EFFECT_LEDGER_UNAVAILABLE"
    assert calls.await_count == 2
    await drain_pending()
