from __future__ import annotations

from unittest.mock import AsyncMock, Mock

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.execution.function_calling.step_models import FunctionCallingStepState, StepExecutionContext
from magi.agent.execution.function_calling.tool_batch_journal import FunctionCallingToolBatchJournal, ToolExecutionRecord
from magi_plugin_sdk.hooks import HookDecision
from magi.events.domain_payloads import SpanCompleted
from magi.events.events import EventTypes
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
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    return orchestrator, bus


async def _execute(orchestrator, *, call_id: str, text: str):
    return await orchestrator._execute_tool_call(
        instructions=RunInstructions(""),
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
async def test_function_calling_host_uses_one_service(runtime, monkeypatch):
    orchestrator, bus = runtime
    service = orchestrator._tool_invocation_service
    invoke = AsyncMock(wraps=service.invoke)
    monkeypatch.setattr(service, "invoke", invoke)

    first = await _execute(orchestrator, call_id="call-1", text="first result")
    second = await _execute(orchestrator, call_id="call-2", text="second result")

    assert first.success is True
    assert second.success is True
    assert (first.tool_call_id, first.data) == ("call-1", "first result")
    assert (second.tool_call_id, second.data) == ("call-2", "second result")
    assert invoke.await_count == 2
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
        instructions=RunInstructions(""),
        tool_call=call, user_id="user-1", session_id="session-1", turn_id="turn-1",
        execution_preset="chat", execution_agent_id="chat:user-1", execution_workspace=None, run_id="run-1",
    )
    assert result.success
    assert result.effect_metadata.effect_class.value == expected_effect
    state = FunctionCallingStepState(instructions=RunInstructions(""), messages=[], effective_system_prompt="system", tools=[])
    await FunctionCallingToolBatchJournal(orchestrator).record_execution(
        state=state, record=ToolExecutionRecord(tool_call=call, result=result, fingerprint="call"),
        ctx=StepExecutionContext(
            instructions=RunInstructions("test"), user_id="user-1", session_id="session-1", turn_id="turn-1",
            run_id="run-1", run_revision=0, execution_preset="chat", execution_agent_id="chat:user-1",
            execution_workspace=None,
        ), iteration=1,
    )
    assert state.tool_evidence[0].effect_class == expected_effect


@pytest.mark.asyncio
async def test_only_dispatched_proposals_are_admitted_to_the_journal(runtime, monkeypatch):
    from magi.agent.execution.function_calling.step_tool_batch import FunctionCallingToolBatchExecutor
    from magi.agent.execution.journal import AgentRunJournal
    from magi.control.run_control import null_run_control
    from magi.runtime_trace.run_events import AgentRunEventType

    host, bus = runtime
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        side_effect=[HookDecision.deny("Rejected"), HookDecision.cont(), HookDecision.cont()],
    ))
    state = FunctionCallingStepState(
        instructions=RunInstructions("Echo"), messages=[], effective_system_prompt="system",
        tools=host._build_tools_parameter(["echo"]),
        journal=AgentRunJournal(run_id="r", user_id="u", session_id="s", turn_id="t"),
    )
    calls = [
        ToolCall("denied", "echo", {"text": "first"}),
        ToolCall("repeat", "echo", {"text": "first"}),
        ToolCall("unoffered", "other", {}),
        ToolCall("accepted", "echo", {"text": "second"}),
    ]
    records, _ = await FunctionCallingToolBatchExecutor(host)._execute_tool_batch(
        state=state, iteration=1, iteration_started_at_ms=None, cancel_token=null_run_control().abort_token,
        tool_calls=calls, ctx=StepExecutionContext(
            instructions=state.instructions, user_id="u", session_id="s", turn_id="t",
            run_id="r", run_revision=0, execution_preset="chat", execution_agent_id="chat", execution_workspace=None,
        ),
    )
    assert [r.result.error_code for r in records] == [
        "HOOK_DENIED", "REPEATED_FAILED_TOOL_CALL", "TOOL_NOT_OFFERED", None,
    ]
    assert records[-1].result.data == "second"
    bus.publish.assert_awaited_once()
    assert [
        event.payload["tool_call_id"] for event in state.journal.events
        if event.event_type is AgentRunEventType.TOOL_EFFECT_ADMITTED
    ] == ["accepted"]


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
        instructions=RunInstructions(""),
        messages=[], effective_system_prompt="system",
        selected_tool_names=["echo"], tools=host._build_tools_parameter(["echo"]),
    )
    state.journal = AgentRunJournal(run_id="run-1", user_id="user-1", session_id="session-1", turn_id="turn-1")
    batch = FunctionCallingToolBatchExecutor(host)
    returned = []
    record_execution = batch._journal.record_execution

    async def observe_record(**kwargs):
        result = await record_execution(**kwargs)
        returned.append(result)
        return result

    monkeypatch.setattr(batch._journal, "record_execution", observe_record)
    execution = asyncio.create_task(batch._execute_tool_batch(
        state=state, iteration=1, iteration_started_at_ms=None, cancel_token=control.abort_token,
        tool_calls=[ToolCall(id=str(i), name="echo", arguments={"text": str(i)}) for i in range(2)],
        ctx=StepExecutionContext(
            instructions=RunInstructions("test"), user_id="user-1", session_id="session-1", turn_id="turn-1",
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
    assert returned == state.tool_evidence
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
    if when == "during":
        replay = await _execute(host, call_id="again", text="0")
        assert replay.error_code == "TOOL_EFFECT_UNCERTAIN"
        assert dispatched == ["0"]


@pytest.mark.asyncio
async def test_todo_proof_is_host_owned_and_cannot_be_supplied_by_model(runtime, monkeypatch, tmp_path):
    from magi.agent.execution.plan_evidence import PlanEvidence
    from magi.tools.effect_ledger import ToolEffectState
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
            instructions=RunInstructions(""),
            tool_call=ToolCall(id=name, name="file_read", arguments={"path": name}),
            user_id="user-1", session_id="session-1", turn_id="turn-1", execution_preset="chat",
            execution_agent_id="chat:user-1", execution_workspace=str(tmp_path), run_id="run-1",
        )
        assert result.success and result.action_receipts[0].confirmed
        reads.append(ToolExecutionEvidence(
            "file_read", True, "read_only", "read_only", evidence_id=name, result=result.data,
            action_receipts=result.action_receipts,
        ))
    settled = PlanEvidence.for_dispatch(reads, "Read A.txt")

    async def call(ref):
        return await host._execute_tool_call(
            instructions=RunInstructions(""),
            tool_call=ToolCall(id=f"close-{ref}", name="todo_write", arguments={
                "expected_version": 0, "required": True,
                "items": [{
                    "status": "completed", "content": "Read A.txt", "proof": "file_read",
                    "target": "A.txt", "evidence_refs": [ref],
                }],
            }),
            user_id="user-1", session_id="session-1", turn_id="turn-1", execution_preset="chat",
            execution_agent_id="chat:user-1", execution_workspace=None, run_id="run-1", plan_evidence=settled,
        )

    rejected = await call("made-up")
    assert not rejected.success and "evidence" in rejected.error
    assert rejected.effect_state is ToolEffectState.FAILED_NO_EFFECT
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
            instructions=RunInstructions("Apply changes"), user_id="owner", session_id="s", turn_id="t",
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


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["hook", "authorization", "admission", "validation", "unbind", "replace_ledger"])
async def test_reinstallation_and_ledger_teardown_revoke_pending_calls(runtime, stage, monkeypatch):
    import sqlite3
    from magi.agent.background import BackgroundTaskStore

    orchestrator, _ = runtime
    registry = orchestrator.tool_registry
    tool = registry.get_tool("echo")
    tool.schema.effect_class = "external_write"
    tool.schema.effect_replay_policy = "non_idempotent"
    ledger = registry.effect_ledger
    calls = AsyncMock(return_value=ToolResult(success=True))
    monkeypatch.setattr(tool, "execute", calls)

    def reinstall():
        assert registry.unregister("echo")
        registry.register(_EchoTool, tool_instance=tool)

    if stage == "hook":
        async def pre(*args, **kwargs):
            reinstall()
            return HookDecision.cont()

        monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", pre)
    if stage == "authorization":
        gateway = orchestrator._resolve_permission_gateway()
        gate = gateway.gate

        async def authorize(**kwargs):
            result = await gate(**kwargs)
            reinstall()
            return result

        monkeypatch.setattr(gateway, "gate", authorize)
    if stage == "admission":
        begin = ledger.begin_tool_effect

        async def change(*args, **kwargs):
            result = await begin(*args, **kwargs)
            reinstall()
            return result

        monkeypatch.setattr(ledger, "begin_tool_effect", change)

    async def validate(parameters):
        if stage == "validation":
            reinstall()
        if stage == "unbind":
            registry.unbind_tool_effect_ledger()
        if stage == "replace_ledger":
            registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=ledger.db_path))
        return True, None

    check = AsyncMock(side_effect=validate)
    monkeypatch.setattr(tool, "validate_parameters", check)
    result = await _execute(orchestrator, call_id="replace", text="private")
    assert not result.success and result.error_code == "POLICY_BLOCKED"
    assert result.effect_metadata.effect_class.value == "external_write"
    calls.assert_not_awaited()
    assert check.await_count == int(stage in {"validation", "unbind", "replace_ledger"})
    with sqlite3.connect(ledger.db_path) as db:
        rows = db.execute("SELECT state FROM tool_effect_attempts").fetchall()
    if stage in {"hook", "authorization"}:
        assert not rows and result.effect_state is None
    else:
        assert rows == [("failed_no_effect",)]
        assert result.effect_state.value == "failed_no_effect"


@pytest.mark.asyncio
async def test_completed_effect_uses_dispatched_metadata_after_self_removal(runtime, monkeypatch):
    orchestrator, _ = runtime
    registry = orchestrator.tool_registry
    tool = registry.get_tool("echo")
    tool.schema.effect_class = "local_write"
    tool.schema.effect_replay_policy = "reconcilable"

    async def replace_tool(parameters, context):
        assert registry.unregister("echo")
        registry.register(_EchoTool)
        return ToolResult(success=True, data="ok")

    monkeypatch.setattr(tool, "execute", replace_tool)
    result = await _execute(orchestrator, call_id="replace", text="first")
    assert result.success and result.effect_state.value == "succeeded"
    assert result.effect_metadata.effect_class.value == "local_write"
    assert result.effect_metadata.replay_policy.value == "reconcilable"
    next_result = await _execute(orchestrator, call_id="read", text="second")
    assert next_result.success and next_result.effect_state is None
    assert next_result.effect_metadata.effect_class.value == "read_only"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "terminal", ["partial", "completed", "failed", "cancelled"],
)
async def test_child_receipt_settles_the_launched_worker_once_across_poll_steps(
    runtime, runtime_paths_with_schema, terminal,
):
    from magi.agent.execution.contracts import RunContextManifest
    from magi.agent.execution.function_calling.types import ToolCallResult
    from magi.agent.execution.journal import AgentRunJournal
    from magi.runtime_trace import RuntimeTraceStore
    from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService
    from magi.runtime_trace.run_events import AgentRunEventType

    host, _ = runtime
    scope = dict(user_id="user-1", session_id="session-1", turn_id="turn-1")
    store = RuntimeTraceStore(db_path=str(runtime_paths_with_schema.runtime_trace_db_path))
    await store.initialize()
    try:
        journal = AgentRunJournal(run_id="run-1", store=store, **scope)
        await journal.record_manifest(RunContextManifest(
            run_id="run-1", prompt_assembly_version="test", system_prompt_hash="system",
            system_prompt_size_bytes=6, message_fingerprints=(), tool_catalog=("agent",),
            tool_schema_hashes={"agent": "tools"}, created_at_ms=1, **scope,
        ))
        await journal.append(AgentRunEventType.RUN_STARTED)
        state = FunctionCallingStepState(
            instructions=RunInstructions("Review the notes"),
            messages=[], effective_system_prompt="system", tools=[], run_id="run-1", journal=journal,
        )
        ctx = StepExecutionContext(
            instructions=state.instructions, run_id="run-1", run_revision=0, execution_preset="chat",
            execution_agent_id="chat:user-1", execution_workspace=None, **scope,
        )
        for step, (action, observed) in enumerate(
            [("launch", "running"), ("await", terminal), ("status", terminal)], 1,
        ):
            call = ToolCall(id=f"call-{step}", name="agent", arguments={"action": action})
            result = ToolCallResult(
                tool_call_id=call.id, tool_name=call.name, success=action != "await" or observed == "completed",
                data={"child_run_id": "child-1", "status": observed, "preset": "review", "worker_id": "worker"},
            )
            await FunctionCallingToolBatchJournal(host).record_execution(
                state=state, ctx=ctx, iteration=step,
                record=ToolExecutionRecord(tool_call=call, result=result, fingerprint=call.id),
            )
        await journal.append(AgentRunEventType.RUN_COMPLETED, payload={"delivery_status": "completed"})
        first_receipt = next(
            event for event in journal.events
            if event.event_type in {AgentRunEventType.CHILD_CANCELLED, AgentRunEventType.CHILD_COMPLETED}
        )
    finally:
        await store.shutdown()

    reader = ChatTraceReadService(db_path=runtime_paths_with_schema.runtime_trace_db_path)
    detail = await reader.aget_execution_detail(**scope)
    assert detail is not None
    assert detail["status"] == "completed"
    steps = detail["root"]["children"]
    workers = [node for step in steps for node in step["children"] if node["kind"] == "worker"]
    assert [(node["id"], node["status"]) for node in workers] == [("child:child-1", terminal)]
    assert workers[0]["ended_at"] == first_receipt.created_at_ms / 1000
    assert workers[0] in steps[0]["children"]
    assert steps[0]["status"] == terminal
    assert steps[0]["ended_at"] >= workers[0]["ended_at"]
    assert detail["summary"]["active_steps"] == 0
    assert detail["summary"]["runtime_metrics"]["child_fanout"] == 1
    assert detail["summary"]["runtime_metrics"]["child_cancellations"] == int(terminal == "cancelled")


@pytest.mark.asyncio
async def test_tool_inspection_reports_authorized_arguments_without_rewriting_the_proposal(
    runtime, runtime_paths_with_schema, monkeypatch,
):
    import json

    from magi.runtime_trace import RuntimeTraceStore
    from magi.runtime_trace.ids import tool_span_id

    host, bus = runtime
    store = RuntimeTraceStore(db_path=str(runtime_paths_with_schema.runtime_trace_db_path))
    await store.initialize()
    host.runtime_trace_store = store
    authorized = {"text": "reviewed"}
    monkeypatch.setattr(
        "magi.hooks.dispatch.dispatch_hook", AsyncMock(return_value=HookDecision.modify(arguments=authorized)),
    )
    proposal = ToolCall(id="c", name="echo", arguments={"text": "draft"})
    params = dict(
        user_id="u", session_id="s", turn_id="t", execution_preset="chat", run_id="r", run_revision=0,
        execution_agent_id="chat:u", execution_workspace=None, instructions=RunInstructions("Echo the reviewed text"),
    )
    try:
        result = await host._execute_tool_call(**params, tool_call=proposal, iteration=1)
        assert result.success and result.data == "reviewed"
        state = FunctionCallingStepState(
            instructions=params["instructions"], run_id="r", messages=[], effective_system_prompt="", tools=[],
        )
        await FunctionCallingToolBatchJournal(host).record_execution(
            state=state, ctx=StepExecutionContext(**params), iteration=1,
            record=ToolExecutionRecord(tool_call=proposal, result=result, fingerprint="original"),
        )
        span_id = tool_span_id("r", 1, "c")
        invocation = bus.publish.await_args.args[0].data
        assert invocation.parent_span_id == span_id
        assert json.loads(invocation.attributes["arguments_json"]) == authorized
        assert proposal.arguments == {"text": "draft"}
        inspected = await store.get_tool_call(span_id)
        assert json.loads(inspected.arguments_json) == authorized
    finally:
        await store.shutdown()
