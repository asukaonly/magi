from __future__ import annotations

from _shared.chat_inputs import accept_chat_input
from magi.agent.budget_root import TaskBudgetRoot
from magi.config.models import BackgroundTasksSettings
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from typing import Any

import pytest

from _shared.chat_handler import assembled_prompt, chat_dependencies
from magi.context.contracts import PromptPackage

from magi.agent.background import (
    BackgroundTaskManager,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
    BackgroundTaskStore,
)
from magi.agent.background.executor import BackgroundTaskRunResult
from magi.agent.background.launch import (
    BackgroundLaunchService,
    build_background_run_fn,
    build_spec_from_request,
)
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.agent.task_agents.handlers.contracts import ChatExecutionRequest, ChatRuntimeContext, PreparedAgentRunRequest, TurnAdmissionDecision
from magi.agent.run_triggers import build_user_message_trigger
from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
from magi.control.run_control import RetractRequested
from magi.i18n import language_context
from magi.agent.task_agents.handlers.handlers import AgentRunHandler
from magi_plugin_sdk.run_trigger import RunTrigger

from magi.control.cancel import CancelToken, EventCancelToken, null_cancel_token
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import ExecutionOutcome
from magi.agent.execution.checkpoint import AgentRunCheckpoint
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.agent.execution.task_budget import (
    consume_task_llm_calls,
    current_task_budget,
)
from magi.agent.task_agents.common.contracts import (
    CapabilitySelection,
    IncomingFactKind,
    UserMessagePayload,
)
from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
from magi.control.session_store import ControlSessionStore
# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------


def _make_request(
    *,
    user_message: str = "summarise the recent PRs",
    tools: list[str] | None = None,
    workspace_path: str | None = None,
    turn_id: str = "turn-1",
) -> PreparedAgentRunRequest:
    payload = UserMessagePayload(
        user_id="u1",
        session_id="s1",
        content=user_message,
        attachments=[],
        workspace_path=workspace_path,
        turn_id=turn_id,
    )
    trigger = build_user_message_trigger(
        source="api", requester="u1", content=user_message, turn_id=turn_id,
    )
    context = ChatRuntimeContext(
        active_run=AgentRun("s1", "run-detached", root_turn_id=turn_id, trigger=trigger),
        conversation_history=[],
        latest_fact=None,
        recent_facts=[],
        batch_facts=[],
        agent_id="chat:u1",
        agent_type="chat",
        runtime_key="chat:u1",
        user_id="u1",
        session_id="s1",
        history=[],
        latest_user_message=user_message,
        incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
        latest_payload=payload,
    )
    admission = TurnAdmissionDecision(
        run_kind="chat",
        execution_mode=None,
    )
    return PreparedAgentRunRequest(
        prompt_context=assembled_prompt(), attachments=[],
        mode=None,
        context=context,
        admission=admission,
        capabilities=CapabilitySelection(tools=list(tools or [])),
    )


def _make_checkpoint(run_id: str = "run-detached", turn_id: str = "turn-1") -> AgentRunCheckpoint:
    policy = ReasoningPolicy()
    return AgentRunCheckpoint(
        instructions=RunInstructions("detached chat task"),
        user_id="u1", session_id="s1", turn_id=turn_id,
        requires_authorization=False, allow_memory_lookup=True,
        run_id=run_id,
        messages=[{"role": "user", "content": "detached chat task"}],
        effective_system_prompt=f"system\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        iteration=1,
        reasoning_policy=policy,
        reasoning_state=ReasoningState.start(policy),
    )


@pytest.mark.parametrize("original, requested, expected", [(120, None, 120), (9, None, 9), (9, 50, 9), (9, 6, 6)])
def test_handoff_preserves_or_tightens_the_accepted_step_limit(original, requested, expected):
    request = _make_request()
    checkpoint = _make_checkpoint()
    checkpoint.step_limit = original
    spec = build_spec_from_request(
        request, trigger=request.context.active_run.trigger, checkpoint=checkpoint, max_iterations=requested,
    )
    assert spec.max_iterations == expected
    assert AgentRunCheckpoint.from_dict(spec.agent_run_checkpoint).step_limit == original


@pytest.fixture
async def manager(runtime_paths_with_schema) -> BackgroundTaskManager:
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))

    async def _noop_run(task: Any, token: CancelToken) -> BackgroundTaskRunResult:
        return BackgroundTaskRunResult(summary="", result_payload={})

    mgr = BackgroundTaskManager(store=store, run_fn=_noop_run, settings=BackgroundTasksSettings(max_concurrent=1))
    await mgr.start()
    try:
        yield mgr
    finally:
        await mgr.stop()


# ----------------------------------------------------------------------
# build_spec_from_request
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "workspace,expected_workspace",
    [(" /home/u/repos/energy ", "/home/u/repos/energy"), ("   ", None), (None, None)],
)
def test_build_spec_captures_request_snapshot(workspace, expected_workspace) -> None:
    request = _make_request(
        user_message="deep research: renewable energy storage trends",
        tools=["web-search"],
        workspace_path=workspace,
        turn_id="turn-xyz",
    )

    spec = build_spec_from_request(
        request,
        trigger=request.context.active_run.trigger,
        checkpoint=_make_checkpoint(turn_id="turn-xyz"),
    )

    assert spec.user_id == "u1"
    assert spec.session_id == "s1"
    assert spec.origin_turn_id == "turn-xyz"
    assert spec.goal == "deep research: renewable energy storage trends"
    assert spec.title == "deep research: renewable energy storage trends"
    assert spec.selected_tools == ["web-search"]
    assert spec.workspace_path == expected_workspace
    assert spec.trigger == request.context.active_run.trigger
    assert spec.interactive_request
    assert spec.budget_root == TaskBudgetRoot("chat", "turn-xyz")
    assert spec.run_id == "run-detached"
    assert spec.agent_run_checkpoint == _make_checkpoint(turn_id="turn-xyz").to_dict()


@pytest.mark.asyncio
async def test_detach_uses_the_same_admitted_tools_as_the_foreground_run():
    requested = ["memory_query", "trace_query", "personal_task_query", "attention_watch_update", "current_time"]
    origin = _make_request(user_message="Do not use my memory.", tools=requested)
    origin.context.user_payload.skill_invocation = {
        "name": "review", "content_hash": "id", "rendered_prompt": "Review time.",
        "allowed_tools": ["current_time"],
    }
    admission = ChatTurnAdmissionService().resolve(origin.context)
    admission.allow_memory_lookup = False
    deps = chat_dependencies()
    deps.context_service.build_prompt_package.return_value = PromptPackage(assembled_prompt(), SYSTEM_PROMPT_CACHE_BOUNDARY)
    handler = AgentRunHandler(deps)
    prepared = await handler.build_request(ChatExecutionRequest(
        mode=origin.mode, context=origin.context, admission=admission, capabilities=origin.capabilities,
    ))
    run = handler._build_agent_run_request(prepared, execution_workspace=None, turn_id="turn-1", control=None)
    checkpoint = _make_checkpoint()
    checkpoint.allow_memory_lookup = run.allow_memory_lookup
    spec = build_spec_from_request(prepared, trigger=origin.context.active_run.trigger, checkpoint=checkpoint)
    assert origin.capabilities.tools == requested
    assert deps.context_service.build_prompt_package.await_args.kwargs["tools"] == ["current_time"]
    assert run.selected_tools == ["current_time"]
    assert not spec.allow_memory_lookup
    restored = BackgroundTaskSpec.from_dict(spec.to_dict())
    assert restored.selected_tools == run.selected_tools
    assert restored.skill_preapproval_rules == tuple(rule.display for rule in run.skill_preapproval_rules) == ("current_time",)


def test_build_spec_rejects_incomplete_checkpoint() -> None:
    with pytest.raises(KeyError, match="run_id"):
        AgentRunCheckpoint.from_dict({})


@pytest.mark.parametrize(
    "message,expected_title",
    [
        ("a" * 200, "a" * 77 + "..."),
        ("Do the thing\nand then some\ncontinued", "Do the thing"),
        ("", "background task"),
        (" \n ", "background task"),
    ],
)
def test_background_title_shortens_display_without_changing_goal(message, expected_title):
    request = _make_request(user_message=message)
    spec = build_spec_from_request(
        request, trigger=request.context.active_run.trigger, checkpoint=_make_checkpoint(),
    )
    assert spec.title == expected_title
    assert spec.goal == message


def test_build_spec_honours_timeout_and_iteration_overrides() -> None:
    request = _make_request()

    spec = build_spec_from_request(
        request,
        trigger=request.context.active_run.trigger,
        checkpoint=_make_checkpoint(),
        timeout_seconds=600,
        max_iterations=5,
    )

    assert spec.timeout_seconds == 600
    assert spec.max_iterations == 5


# ----------------------------------------------------------------------
# BackgroundLaunchService
# ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("language,expected", [("zh-CN", "已加入后台队列"), ("en", "Queued")])
@pytest.mark.parametrize("external_trigger", [False, True])
async def test_launch_acknowledges_the_durable_task_with_complete_trigger(
    manager, language, expected, external_trigger, monkeypatch,
):
    service = BackgroundLaunchService(manager)
    request = _make_request(
        user_message="deep research job", tools=["web-search"], turn_id="turn-7"
    )
    if external_trigger:
        request.context.active_run.trigger = RunTrigger(
            trigger_type="external_inbound", source_channel="weixin", requester="u1",
            priority="foreground", correlation=["turn-7"],
        )
    trigger = request.context.active_run.trigger
    handler = AgentRunHandler(SimpleNamespace(background_launch_service=service, notify_control_ready=AsyncMock()))
    outcome = ExecutionOutcome(status="detached", content="", snapshot=_make_checkpoint(turn_id="turn-7"))
    monkeypatch.setattr(handler, "_execute_orchestrator_run", AsyncMock(return_value=outcome))
    with language_context(language):
        result = await handler.execute(request)
    task_id = result.message_payload["background_task_id"]
    stored = await manager.get_task(task_id)
    assert stored is not None
    assert stored.spec.goal == "deep research job"
    assert stored.spec.selected_tools == ["web-search"]
    assert stored.spec.origin_turn_id == "turn-7"
    assert stored.spec.interactive_request
    assert stored.spec.trigger == trigger
    assert result.mode is None
    assert result.turn_id == "turn-7"
    assert result.message_payload == {
        "background_task_id": task_id,
        "background_task_title": "deep research job",
        "background_task_attempt": stored.attempt_index,
    }
    assert result.response_text.startswith(expected)
    assert "deep research job" not in result.response_text


@pytest.mark.asyncio
async def test_failed_handoff_never_exposes_the_checkpoint_or_reports_success(manager, monkeypatch):
    service = BackgroundLaunchService(manager)
    request = _make_request()
    handler = AgentRunHandler(SimpleNamespace(background_launch_service=service, notify_control_ready=AsyncMock()))

    async def redirected(*args, **kwargs):
        request.context.active_run.trigger.payload["delivery_targets"] = [{"session_id": "other"}]
        return ExecutionOutcome(status="detached", content="Started", snapshot=_make_checkpoint())

    monkeypatch.setattr(handler, "_execute_orchestrator_run", redirected)
    result = await handler.execute(request)
    assert result.execution_outcome["status"] == "failed"
    assert result.execution_outcome["failure_reason"] == "handoff_failed"
    assert result.execution_outcome["snapshot"] is None
    assert not result.response_text
    assert "background_task_id" not in result.message_payload
    assert await manager.store.list_tasks() == []


# ----------------------------------------------------------------------
# build_background_run_fn
# ----------------------------------------------------------------------


class _RecordingOrchestrator:
    """Stand-in for the unified orchestrator."""

    def __init__(self, outcome: ExecutionOutcome) -> None:
        self._outcome = outcome
        self.calls: list[Any] = []

    async def run(self, run_input: Any) -> ExecutionOutcome:
        self.calls.append(run_input)
        return self._outcome


class _BudgetConsumingOrchestrator:
    def __init__(self) -> None:
        self.roots: list[str | None] = []

    async def run(self, _run_input: Any) -> ExecutionOutcome:
        budget = current_task_budget()
        self.roots.append(budget.root.key if budget and budget.root else None)
        await consume_task_llm_calls()
        return ExecutionOutcome(
            status="completed", delivery_status="completed",
            content="done",
            tool_failures=[],
            iterations=1,
        )


@pytest.mark.asyncio
async def test_run_fn_wraps_execute_with_tools_outcome() -> None:
    outcome = ExecutionOutcome(
        status="completed", delivery_status="completed",
        content="final answer",
        tool_failures=[],
        iterations=3,
    )
    orchestrator = _RecordingOrchestrator(outcome)
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        run_plan_store=ControlSessionStore(),
    )

    spec = BackgroundTaskSpec(
        user_id="u1",
        session_id="s1",
        origin_turn_id="turn-1",
        title="T",
        goal="do the thing",
        selected_tools=["web-search"],
        skill_preapproval_rules=("bash(git diff *)",),
        system_prompt=f"stable prompt\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        working_context="run-local guidance",
        ephemeral_context="launch snapshot",
        workspace_path="/w",
        trigger=RunTrigger("agent_self", None, "u1", "background"),
        max_iterations=7,
        timeout_seconds=600,
    )
    from magi.agent.background.contracts import BackgroundTask

    task = BackgroundTask.new(spec)

    result = await run_fn(task, null_cancel_token())

    assert isinstance(result, BackgroundTaskRunResult)
    assert result.summary == "final answer"
    assert result.result_payload["status"] == "completed"
    assert len(orchestrator.calls) == 1
    call = orchestrator.calls[0]
    assert call.turn.text == "do the thing"
    assert call.selected_tools == ["web-search"]
    assert call.user_id == "u1"
    assert call.session_id == "s1"
    assert call.execution_workspace == "/w"
    assert call.system_prompt.endswith(SYSTEM_PROMPT_CACHE_BOUNDARY)
    assert "# Runtime World State" in call.runtime_world_state
    assert "* Working Directory: /w" in call.runtime_world_state
    assert call.working_context == "run-local guidance"
    assert call.ephemeral_context == "launch snapshot"
    assert call.max_iterations == 7
    assert call.execution_preset == "background"
    assert call.execution_agent_id == f"background:{task.task_id}"
    assert [rule.display for rule in call.skill_preapproval_rules] == ["bash(git diff *)"]
    # Cancellation is plumbed through.
    assert call.control is not None
    assert call.control.cancel_token is not None


@pytest.mark.asyncio
async def test_run_fn_rejects_blocked_agent_outcome() -> None:
    orchestrator = _RecordingOrchestrator(
        ExecutionOutcome(
            status="blocked",
            content="Completion was blocked.",
            failure_reason="uncertain_effect",
            error_text="External effect outcome is uncertain.",
        )
    )
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        run_plan_store=ControlSessionStore(),
    )
    from magi.agent.background.contracts import BackgroundTask

    task = BackgroundTask.new(
        BackgroundTaskSpec(
            trigger=RunTrigger("agent_self", None, "u", "background"),
            user_id="u",
            session_id="s",
            origin_turn_id="t",
            title="T",
            goal="g",
        )
    )

    result = await run_fn(task, null_cancel_token())
    assert result.status is BackgroundTaskStatus.FAILED
    assert result.error == "uncertain_effect"
    assert result.summary == "Completion was blocked."
    assert result.result_payload == orchestrator._outcome.receipt()
    assert "error_text" not in result.result_payload


@pytest.mark.asyncio
async def test_run_fn_passes_cancel_token_through() -> None:
    outcome = ExecutionOutcome(status="cancelled", content="", tool_failures=[], iterations=1)
    orchestrator = _RecordingOrchestrator(outcome)
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        run_plan_store=ControlSessionStore(),
    )

    token = EventCancelToken()
    spec = BackgroundTaskSpec(
        user_id="u",
        session_id="s",
        origin_turn_id="t",
        title="T",
        goal="g",
        trigger=RunTrigger("agent_self", None, "u", "background"),
    )
    from magi.agent.background.contracts import BackgroundTask

    task = BackgroundTask.new(spec)

    with pytest.raises(asyncio.CancelledError):
        await run_fn(task, token)

    assert orchestrator.calls[0].control.cancel_token is token
    assert orchestrator.calls[0].system_prompt.endswith(
        SYSTEM_PROMPT_CACHE_BOUNDARY
    )
    assert "# Runtime World State" in orchestrator.calls[0].runtime_world_state


@pytest.mark.asyncio
async def test_standalone_run_rehydrates_task_budget_across_retries(
    runtime_paths_with_schema,
) -> None:
    store = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    orchestrator = _BudgetConsumingOrchestrator()
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        background_task_budget_store=store,
        run_plan_store=ControlSessionStore(),
    )
    from magi.agent.background.contracts import BackgroundTask

    task = BackgroundTask.new(
        BackgroundTaskSpec(
            user_id="u",
            session_id="s",
            origin_turn_id="",
            title="T",
            goal="g",
            trigger=RunTrigger("scheduled", "scheduler", "u", "background"),
            execution_preset="scheduled", allow_memory_lookup=False,
        )
    )
    await store.create_task(task)

    await run_fn(task, null_cancel_token())
    await run_fn(task, null_cancel_token())

    state = await store.ensure_task_execution_budget(
        root_turn_id=task.task_id,
        max_llm_calls=30,
        max_worker_launches=8,
    )
    assert orchestrator.roots == [task.task_id, task.task_id]
    assert state == (30, 2, 8, 0)


@pytest.mark.asyncio
async def test_chat_background_run_continues_root_turn_budget(
    runtime_paths_with_schema,
) -> None:
    chat_store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await accept_chat_input(chat_store,
        session_id="s",
        user_id="u",
        turn_id="turn-root",
        message_text="continue in background",
        created_at_ms=100,
    )
    background_store = BackgroundTaskStore(
        db_path=str(runtime_paths_with_schema.background_tasks_db_path)
    )
    orchestrator = _BudgetConsumingOrchestrator()
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        chat_task_budget_store=chat_store,
        background_task_budget_store=background_store,
        run_plan_store=ControlSessionStore(),
    )
    from magi.agent.background.contracts import BackgroundTask

    task = BackgroundTask.new(
        BackgroundTaskSpec(
            user_id="u",
            session_id="s",
            origin_turn_id="turn-root",
            title="T",
            goal="g",
            trigger=RunTrigger("user_message", "chat_sse", "u", "foreground"),
            budget_root=TaskBudgetRoot("chat", "turn-root"),
        )
    )
    await background_store.create_task(task)

    await run_fn(task, null_cancel_token())
    await run_fn(task, null_cancel_token())

    state = await chat_store.ensure_task_execution_budget(
        root_turn_id="turn-root",
        max_llm_calls=30,
        max_worker_launches=8,
    )
    assert orchestrator.roots == ["turn-root", "turn-root"]
    assert state == (30, 2, 8, 0)


@pytest.mark.asyncio
async def test_run_fn_resumes_from_agent_checkpoint(runtime_paths_with_schema) -> None:
    chat_store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await accept_chat_input(chat_store,
        session_id="s1", user_id="u1", turn_id="turn-1", message_text="detach", created_at_ms=100,
    )
    await chat_store.ensure_task_execution_budget(root_turn_id="turn-1", max_llm_calls=42, max_worker_launches=2)
    outcome = ExecutionOutcome(
        status="completed", delivery_status="completed", content="resumed answer", tool_failures=[], iterations=2
    )
    orchestrator = _RecordingOrchestrator(outcome)
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        run_plan_store=ControlSessionStore(),
        chat_task_budget_store=chat_store,
    )

    snapshot_messages = [
        {"role": "user", "content": "please analyse the repo"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "tool_call_id": "c1", "content": "{}"},
    ]
    policy = ReasoningPolicy()
    checkpoint = AgentRunCheckpoint(
        instructions=RunInstructions("please analyse the repo"),
        user_id="u1", session_id="s1", turn_id="turn-1",
        requires_authorization=False, allow_memory_lookup=True,
        run_id="run-1",
        messages=snapshot_messages,
        effective_system_prompt=f"system\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        iteration=1,
        reasoning_policy=policy,
        reasoning_state=ReasoningState.start(policy),
        selected_tool_names=["web-search"],
    )
    spec = BackgroundTaskSpec(
        user_id="u1",
        session_id="s1",
        origin_turn_id="turn-1",
        title="T",
        goal="please analyse the repo",
        run_id="run-1",
        selected_tools=["web-search"],
        trigger=RunTrigger("user_message", "chat_sse", "u1", "foreground", ["turn-1"]),
        budget_root=TaskBudgetRoot("chat", "turn-1"),
        agent_run_checkpoint=checkpoint.to_dict(),
    )
    from magi.agent.background.contracts import BackgroundTask

    task = BackgroundTask.new(spec)
    result = await run_fn(task, null_cancel_token())

    assert result.summary == "resumed answer"
    call = orchestrator.calls[0]
    assert call.checkpoint is not None
    assert call.checkpoint.messages == snapshot_messages
    assert call.run_id == "run-1"
    with pytest.raises(PermissionError, match="already consumed"):
        await run_fn(BackgroundTask.new(spec), null_cancel_token())
    assert len(orchestrator.calls) == 1
    assert await chat_store.ensure_task_execution_budget(
        root_turn_id="turn-1", max_llm_calls=30, max_worker_launches=8,
    ) == (42, 0, 2, 0)


@pytest.mark.parametrize("has_checkpoint", [False, True])
def test_spec_serialization_isolates_checkpoint_in_both_directions(has_checkpoint):
    checkpoint = _make_checkpoint().to_dict() if has_checkpoint else None
    spec = BackgroundTaskSpec(
        user_id="u",
        session_id="s",
        origin_turn_id="t",
        title="T",
        goal="g",
        run_id="run-detached",
        trigger=RunTrigger("user_message", "chat_sse", "u", "foreground"),
        budget_root=TaskBudgetRoot("chat", "t") if has_checkpoint else None,
        agent_run_checkpoint=checkpoint,
    )
    payload = spec.to_dict()
    restored = BackgroundTaskSpec.from_dict(payload)
    assert restored.to_dict() == payload
    if has_checkpoint:
        expected_message = "detached chat task"
        spec.agent_run_checkpoint["messages"][0]["content"] = "mutated source spec"
        assert payload["agent_run_checkpoint"]["messages"][0]["content"] == expected_message
        payload["agent_run_checkpoint"]["messages"][0]["content"] = "mutated serialized payload"
        assert restored.agent_run_checkpoint["messages"][0]["content"] == expected_message
    else:
        assert payload["agent_run_checkpoint"] is None
        assert restored.agent_run_checkpoint is None


@pytest.mark.parametrize("field", ["user_id", "session_id", "turn_id", "run_id", "requires_authorization"])
def test_detach_rejects_rebound_or_unverifiable_checkpoint(field):
    checkpoint = _make_checkpoint()
    setattr(checkpoint, field, True if field == "requires_authorization" else "another")
    request = _make_request()
    with pytest.raises(PermissionError):
        build_spec_from_request(request, trigger=request.context.active_run.trigger, checkpoint=checkpoint)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["revision", "destination", "run", "speaker", "root"])
async def test_detach_rejects_replaced_admission_even_without_recall(manager, change):
    from copy import deepcopy

    request = _make_request()
    admitted = request.context.active_run
    trigger = deepcopy(admitted.trigger)
    if change == "revision":
        admitted.revision += 1
    elif change == "destination":
        admitted.trigger.payload["delivery_targets"] = [{"session_id": "other"}]
    elif change == "speaker":
        trigger = admitted.trigger = RunTrigger("user_message", "chat_sse", "other", "foreground")
    elif change == "root":
        admitted.root_turn_id = "other"
    else:
        admitted.run_id = "new-run"
    with pytest.raises(PermissionError):
        await BackgroundLaunchService(manager).enqueue_from_request(
            request, trigger=trigger, checkpoint=_make_checkpoint(),
            cancel_token=request.context.control.abort_token,
        )
    assert await manager.store.list_tasks() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("withdraw", [True, False])
async def test_foreground_stop_before_detach_commit_rolls_back_the_insert(manager, monkeypatch, withdraw):
    request = _make_request()
    control = request.context.control
    control.cancel_token = EventCancelToken()
    insert = manager.store._insert_task_row
    inserted = []

    async def stop_after_insert(db, task):
        await insert(db, task)
        inserted.append(task.task_id)
        if withdraw:
            control.retract_signal.request(RetractRequested())
        else:
            control.cancel_token.cancel()

    monkeypatch.setattr(manager.store, "_insert_task_row", stop_after_insert)
    with pytest.raises(asyncio.CancelledError):
        await BackgroundLaunchService(manager).enqueue_from_request(
            request, trigger=request.context.active_run.trigger, checkpoint=_make_checkpoint(),
            cancel_token=control.abort_token,
        )
    assert len(inserted) == 1
    assert await manager.store.list_tasks() == []
    assert manager.active_count() == 0

@pytest.mark.asyncio
@pytest.mark.parametrize(("delivery", "status"), [
    ("partial", "partial"), ("completed", "succeeded"), ("uncertain", "failed"),
    ("unknown", "failed"), ("none", "failed"),
])
async def test_loop_termination_does_not_imply_business_success(delivery, status):
    from magi.agent.background.contracts import BackgroundTask

    outcome = ExecutionOutcome(
        status="completed", delivery_status=delivery, content="observations",
        iterations=29, stop_reason="task_budget" if delivery == "partial" else "completed",
    )
    run_fn = build_background_run_fn(
        function_calling_orchestrator=_RecordingOrchestrator(outcome), run_plan_store=ControlSessionStore(),
    )
    task = BackgroundTask.new(BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, "u", "background"),
        user_id="u", session_id="s", origin_turn_id="t", title="T", goal="g",
    ))
    result = await run_fn(task, null_cancel_token())
    assert result.status.value == status
    assert result.result_payload["delivery_status"] == delivery
    assert result.result_payload["stop_reason"] == outcome.stop_reason
    assert result.result_payload["iterations"] == 29
    assert outcome.succeeded == (delivery == "completed")

@pytest.mark.asyncio
async def test_duplicate_handoff_cannot_enqueue_two_attempts_or_retry_the_snapshot(manager):
    service = BackgroundLaunchService(manager)
    request = _make_request()
    checkpoint = _make_checkpoint()
    trigger = request.context.active_run.trigger

    async def admit():
        return await service.enqueue_from_request(
            request, trigger=trigger, checkpoint=checkpoint, cancel_token=null_cancel_token(),
        )

    results = await asyncio.gather(admit(), admit(), return_exceptions=True)
    (denied,) = [item for item in results if isinstance(item, Exception)]
    assert isinstance(denied, ValueError) and "already admitted" in str(denied)
    (task,) = [item for item in results if not isinstance(item, Exception)]
    assert (await manager.get_task(task.task_id)).spec.run_id == checkpoint.run_id
    task.status = BackgroundTaskStatus.FAILED
    assert not manager.can_retry(task)
    task.status = BackgroundTaskStatus.CANCELLED
    assert not manager.can_retry(task)


def test_checkpoint_cannot_detach_under_a_new_budget():
    request = _make_request()
    spec = build_spec_from_request(
        request, trigger=request.context.active_run.trigger, checkpoint=_make_checkpoint(),
    )
    for root in (None, "", "other-turn"):
        with pytest.raises(ValueError, match="original turn|owner and identity"):
            BackgroundTaskSpec.from_dict({**spec.to_dict(), "task_budget_root_turn_id": root})

@pytest.mark.asyncio
async def test_detached_children_from_independent_connections_compete_for_the_last_call(runtime_paths_with_schema):
    from magi.agent.background.contracts import BackgroundTask
    from magi.agent.execution.task_budget import TaskBudgetExceeded

    path = str(runtime_paths_with_schema.background_tasks_db_path)
    store = BackgroundTaskStore(db_path=path)
    parent = BackgroundTask.new(BackgroundTaskSpec(
        trigger=RunTrigger("agent_self", None, "u", "background"),
        user_id="u", session_id="s", origin_turn_id="", title="Root", goal="Bounded work",
    ))
    await store.create_task(parent)
    await store.ensure_task_execution_budget(root_turn_id=parent.task_id, max_llm_calls=1, max_worker_launches=2)

    async def child():
        task = BackgroundTask.new(BackgroundTaskSpec(
            trigger=RunTrigger("agent_self", None, "u", "background"),
            user_id="u", session_id="s", origin_turn_id="", title="Branch", goal="Read",
            budget_root=TaskBudgetRoot("background", parent.task_id), parent_run_id=parent.spec.run_id,
        ))
        await store.create_task(task)
        other = BackgroundTaskStore(db_path=path)
        dispatch = build_background_run_fn(
            function_calling_orchestrator=_BudgetConsumingOrchestrator(),
            background_task_budget_store=other, run_plan_store=ControlSessionStore(),
        )
        return await dispatch(await other.get_task(task.task_id), null_cancel_token())

    results = await asyncio.gather(child(), child(), return_exceptions=True)
    assert sum(isinstance(result, TaskBudgetExceeded) for result in results) == 1
    assert sum(isinstance(result, BackgroundTaskRunResult) for result in results) == 1
    assert await store.ensure_task_execution_budget(
        root_turn_id=parent.task_id, max_llm_calls=60, max_worker_launches=8,
    ) == (1, 1, 2, 0)


def test_durable_task_cannot_charge_two_repositories():
    with pytest.raises(ValueError, match="two budgets"):
        TaskBudgetRoot.from_references(turn_id="origin", task_id="parent")


def test_handoff_compares_the_checkpoint_base_revision_to_the_live_run():
    request, checkpoint = _make_request(), _make_checkpoint()
    checkpoint.instructions = RunInstructions("detached chat task", base_revision=3)
    with pytest.raises(PermissionError, match="admitted root"):
        build_spec_from_request(request, trigger=request.context.active_run.trigger, checkpoint=checkpoint)


def test_resume_keeps_the_base_revision_after_supplements():
    from magi.agent.execution.function_calling import AgentRunRequest
    from magi.agent.turn_input import UserTurnInput

    checkpoint = _make_checkpoint()
    checkpoint.instructions = RunInstructions("detached chat task", base_revision=3).append("More detail")
    request = AgentRunRequest.headless(
        turn=UserTurnInput(text="detached chat task", attachments=[], user_id="u1", session_id="s1"),
        selected_tools=[], user_id="u1", session_id="s1", turn_id="turn-1", checkpoint=checkpoint,
    )
    assert request.run_revision == 3
    assert request.checkpoint.instructions.version == 4
