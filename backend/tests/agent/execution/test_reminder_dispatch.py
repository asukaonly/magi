"""Exercise reminder registration through the chat loop and the real scheduler."""

import json
import time
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from _shared.chat_inputs import delivery_envelope
from agent.agent_run_helpers import run_agent
from magi.agent.background import BackgroundTaskStore
from magi.agent.execution.action_binding import bind_actions
from magi.agent.execution.action_receipts import incomplete_operation
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.plan_evidence import PlanEvidence
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.turn_input import UserTurnInput
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.bootstrap.exports import build_capability_exports
from magi.bootstrap.personal_tasks import PersonalTaskRemindersModule
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.notifications.store import NotificationStore, get_notification_store
from magi.control.run_plan import apply_plan_mutation
from magi.personal_tasks.models import ItemPatch, TaskMutation
from magi.personal_tasks.service import PersonalTaskService
from magi.personal_tasks.store import PersonalTaskStore
from magi.personal_tasks.tools import PersonalTaskUpdateTool
from magi.runtime_trace.provider import resolve_runtime_trace_store
from magi.runtime_trace.store import RuntimeTraceStore
from magi.scheduler import ScheduledTargetType, TriggerType
from magi.scheduler.management import ScheduleActorContext, ScheduleManagementService
from magi.scheduler.service import SchedulerService, dispatch_scheduled_job
from magi.tools.builtin.current_time_tool import CurrentTimeTool
from magi.tools.builtin.schedule_tool import ScheduleTool
from magi.tools.registry import ToolRegistry

REQUEST = "过5分钟提醒我喝水"
CONFIRMATION = "设好了，5分钟后提醒你喝水。"
ZONE = "Asia/Shanghai"


@pytest.fixture
async def reminder_runtime(runtime_paths_with_schema, monkeypatch):
    paths = runtime_paths_with_schema
    chat = SqliteChatRepository(db_path=str(paths.chat_db_path))
    await chat.create_user_turn_once(
        user_id="local_user", session_id="session", turn_id="turn", message_text=REQUEST,
        created_at_ms=int(time.time() * 1000), request_fingerprint="water-turn",
        runtime_envelope={
            **delivery_envelope("local_user", "session", "turn", REQUEST),
            "client_environment": {"os": "macos", "timezone": ZONE},
        },
    )
    monkeypatch.setattr("magi.chat.provider.get_chat_store", lambda: chat)
    tasks = PersonalTaskService(PersonalTaskStore(str(paths.personal_tasks_db_path)))
    scheduler = SchedulerService(db_path=paths.scheduler_db_path, runtime_dir=paths.runtime_dir)
    monkeypatch.setattr("magi.personal_tasks.service._service", tasks)
    monkeypatch.setattr("magi.notifications.store._STORE", NotificationStore(paths.runtime_trace_db_path))
    monkeypatch.setattr("magi.tools.capabilities._provider", build_tool_capabilities)
    context = RuntimeBootstrapContext()
    context.scheduler.scheduler_service = scheduler
    trace = RuntimeTraceStore(db_path=str(paths.runtime_trace_db_path))
    context.runtime_trace.store = trace
    modules = {module.name: module for module in build_capability_exports(context)}
    base, jobs = modules["runtime_base_exports"], modules["runtime_scheduler_exports"]
    reminders = PersonalTaskRemindersModule(context)
    await scheduler.start(paused=True)
    try:
        await trace.initialize()
        await base.init()
        await jobs.init()
        await reminders.init()
        yield tasks, scheduler
    finally:
        await reminders.shutdown()
        await jobs.shutdown()
        await base.shutdown()
        await trace.shutdown()
        await scheduler.stop()
        await chat.shutdown()


@pytest.mark.asyncio
async def test_list_schedules_can_prove_a_lookup_but_not_a_registration(reminder_runtime):
    from magi.agent.execution.function_calling.step_models import FunctionCallingStepState, StepExecutionContext
    from magi.agent.execution.function_calling.step_tool_batch import FunctionCallingToolBatchExecutor
    from magi.agent.execution.instructions import RunInstructions
    from magi.control.common import InteractionBroker
    from magi.control.permission.classifier import RiskClassifier
    from magi.control.permission.gateway import PermissionGateway
    from magi.control.permission.rules import PermissionRuleStore
    from magi.control.run_control import null_run_control
    from magi.control.settings import ControlSettings
    from magi.control.tools import TodoWriteTool

    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    gateway = PermissionGateway(
        classifier=RiskClassifier(), rules=rules, broker=InteractionBroker(), settings_provider=ControlSettings,
    )
    registry = ToolRegistry()
    registry.register(ScheduleTool)
    registry.register(TodoWriteTool)
    host = FunctionCallingOrchestrator(
        permission_gateway=gateway, tool_registry=registry,
        llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
    )
    names = ["schedule", "todo_write"]
    state = FunctionCallingStepState(
        [], "", host._build_tools_parameter(names), RunInstructions("List my schedules."), selected_tool_names=names,
    )
    ctx = StepExecutionContext(
        instructions=state.instructions, user_id="local_user", session_id="session", turn_id="turn", run_id="r",
        run_revision=0, execution_preset="chat", execution_agent_id="chat", execution_workspace=None,
    )
    use = UseContext.capture(owner_id="local_user", sender_ref="local_user", persona_id=None,
                             visibility_scope=OWNER_PRIVATE, purpose="chat")
    with bind_use(use):
        records, _ = await FunctionCallingToolBatchExecutor(host)._execute_tool_batch(
            state=state, iteration=1, iteration_started_at_ms=None, cancel_token=null_run_control().abort_token,
            tool_calls=[ToolCall("list", "schedule", {"action": "list"})], ctx=ctx,
        )
    assert records[0].result.success, records[0].result.error
    observation, = state.tool_evidence
    assert observation.effect_class == "read_only" and not observation.operation_ref
    ref = (observation.evidence_id,)
    proof = PlanEvidence.for_dispatch(state.tool_evidence, "")
    assert proof("tool", "schedule", ref)
    assert not proof("schedule", "one", ref) and not proof("reminder", "one", ref)
    assert json.loads(state.messages[-1]["content"].splitlines()[0])["evidence_ref"] == ref[0]


def _reminder_call(tool, due, schedule_id=None):
    if tool == "personal_task_update":
        args = {
            "action": "create", "request_id": "water-1", "expected_version": 0,
            "fields": {
                "title": "喝水", "kind": "action", "status": "active", "timezone": ZONE,
                "remind_at": due.isoformat(),
                "references": [{"kind": "resource", "id": "bottle", "label": "water"}],
            },
        }
    elif schedule_id is not None:
        args = {"action": "update", "schedule_id": schedule_id, "patch": {
            "trigger": {"trigger_type": "once", "config": {"run_at": due.isoformat()}},
        }}
    else:
        args = {"action": "add", "schedule": {
            "title": "喝水提醒", "trigger": {"trigger_type": "once", "config": {"run_at": due.isoformat()}},
            "target": {"prompt": "提醒用户：该喝水啦。"},
        }}
    return ToolCall(id="water", name=tool, arguments=args)


async def _run_reminder(
    paths,
    tool,
    *,
    schedule_id=None,
    plan=None,
    rejected_first=False,
    parent_id=None,
    execution_workspace=None,
):
    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(paths.background_tasks_db_path)))
    registry.register(CurrentTimeTool)
    registry.register(PersonalTaskUpdateTool if tool == "personal_task_update" else ScheduleTool)
    observations = []
    host = FunctionCallingOrchestrator(
        tool_registry=registry, llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
        tool_observer=observations.append,
    )

    async def respond(**kwargs):
        if not observations:
            call = ToolCall(id="time", name="current_time", arguments={})
        elif len(observations) <= 1 + rejected_first:
            now = datetime.fromisoformat(observations[0].data["local_datetime"])
            call = _reminder_call(tool, now + timedelta(minutes=5), schedule_id)
            if parent_id:
                call.arguments["fields"]["parent_id"] = parent_id
            if rejected_first and len(observations) == 1:
                call = ToolCall(id="bad", name=tool, arguments={**call.arguments, "unexpected": 1})
        else:
            return {"content": CONFIRMATION}
        return {"tool_calls": [call], "assistant_message": {
            "role": "assistant", "content": "", "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }],
        }}

    host._call_llm_with_tools = respond
    use = UseContext.capture(owner_id="local_user", sender_ref="local_user", persona_id=None,
                             visibility_scope=OWNER_PRIVATE, purpose="chat")
    with bind_use(use):
        result = await run_agent(
            host, turn=UserTurnInput(text=REQUEST), user_id="local_user", session_id="session",
            turn_id="turn", system_prompt="Set the requested reminder.", selected_tools=["current_time", tool],
            execution_workspace=str(paths.base_dir) if execution_workspace is None else execution_workspace,
            max_iterations=4,
            run_plan_reader=SimpleNamespace(current=lambda: plan),
        )
    assert [row.tool_name for row in observations] == ["current_time", *([tool] * (1 + rejected_first))]
    assert observations[0].data["basis"] == "interaction_client"
    return result, datetime.fromisoformat(observations[0].data["local_datetime"])


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["personal_task_update", "schedule"])
async def test_relative_reminder_dispatch_and_confirmation(tool, reminder_runtime, runtime_paths_with_schema):
    tasks, scheduler = reminder_runtime
    result, now = await _run_reminder(runtime_paths_with_schema, tool)
    assert not result.tool_failures
    assert result.succeeded and result.content == CONFIRMATION
    assert result.effects.applied == 1
    schedules = await scheduler.repository.list_schedules(enabled_only=True)
    (scheduled,) = [row for row in schedules if row.trigger.trigger_type is TriggerType.ONCE]
    assert scheduled.trigger.config["run_at"] == now.timestamp() + 300
    if tool == "personal_task_update":
        assert scheduled.target_type is ScheduledTargetType.PERSONAL_TASK_REMINDER
        item = (await tasks.store.get("local_user", scheduled.target_key)).item
        assert item.title == "喝水" and item.reminder_synced_revision == item.reminder_revision == 1
        assert [(r.kind, r.id) for r in item.references] == [("resource", "bottle"), ("chat", "turn")]
    else:
        assert scheduled.target_type is ScheduledTargetType.USER_AGENT_TASK
        assert scheduled.target_payload["prompt"] == "提醒用户：该喝水啦。"


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "mismatch"), [
    ("personal_task_update", "time"), ("personal_task_update", "missing_reference"),
    ("personal_task_update", "wrong_reference"), ("schedule", "time"),
])
async def test_wrong_readback_never_confirms_or_repeats_a_write(
    tool, mismatch, reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    tasks, scheduler = reminder_runtime
    if tool == "personal_task_update":
        get_task = tasks.store.get

        async def changed_task(*args, **kwargs):
            detail = await get_task(*args, **kwargs)
            if mismatch == "time":
                detail.item.remind_at = "2040-01-01T00:00:00+08:00"
            elif mismatch == "missing_reference":
                detail.item.references.pop(0)
            else:
                detail.item.references[0].id = "other"
            return detail

        monkeypatch.setattr(tasks.store, "get", changed_task)
    else:
        get_schedule = scheduler.repository.get_schedule

        async def changed_schedule(identity):
            row = await get_schedule(identity)
            if row and row.target_type is ScheduledTargetType.USER_AGENT_TASK:
                return replace(row, trigger=replace(row.trigger, config={"run_at": 4_000_000_000}))
            return row

        monkeypatch.setattr(scheduler.repository, "get_schedule", changed_schedule)
    result, _ = await _run_reminder(runtime_paths_with_schema, tool)
    assert not result.succeeded and CONFIRMATION not in result.content
    assert result.delivery_status == "uncertain" and result.effects.uncertain == 1
    assert result.effects.applied == 0
    rows = await scheduler.repository.list_schedules()
    assert sum(row.trigger.trigger_type is TriggerType.ONCE for row in rows) == 1


@pytest.mark.asyncio
async def test_task_can_commit_while_notification_registration_is_pending(
    reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    tasks, scheduler = reminder_runtime

    async def unavailable(receipt):
        raise RuntimeError("Scheduler temporarily unavailable")

    monkeypatch.setattr(tasks, "on_changed", unavailable)
    result, _ = await _run_reminder(runtime_paths_with_schema, "personal_task_update")
    assert result.partially_delivered and result.failure_reason == "reminder_pending"
    assert result.effects.applied == 1 and CONFIRMATION not in result.content
    assert (await tasks.store.query("local_user", view="all")).total == 1
    assert all(row.trigger.trigger_type is not TriggerType.ONCE for row in await scheduler.repository.list_schedules())


@pytest.mark.asyncio
async def test_paused_project_sync_does_not_prove_registration(reminder_runtime, runtime_paths_with_schema):
    tasks, scheduler = reminder_runtime
    parent = await tasks.mutate("local_user", TaskMutation(
        action="create", request_id="project", fields=ItemPatch(kind="project", title="Paused", status="waiting"),
    ), actor="user")
    result, _ = await _run_reminder(runtime_paths_with_schema, "personal_task_update", parent_id=parent.item.id)
    assert (await tasks.store.query("local_user", view="all")).total == 2
    assert not any(s.trigger.trigger_type is TriggerType.ONCE for s in await scheduler.repository.list_schedules())
    assert result.partially_delivered and result.failure_reason == "reminder_pending"
    assert CONFIRMATION not in result.content


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["move", "pause", "delete", "rename", "detach"])
async def test_plan_follows_actual_project_reminder_changes(reminder_runtime, change):
    from magi.personal_tasks.models import TaskReference

    tasks, scheduler = reminder_runtime
    history = []

    async def mutate(request, action="create", **kwargs):
        command = TaskMutation(action=action, request_id=request, **kwargs)
        saved = await tasks.mutate(
            "local_user", command, actor="agent", references=[TaskReference(kind="chat", id="turn", session_id="session")],
        )
        receipts = bind_actions(
            "personal_task_update", command.model_dump(exclude_unset=True), success=True,
            result=saved.model_dump(mode="json"), user_id="local_user", session_id="session", workspace=None, turn_id="turn",
        )
        assert receipts[0].confirmed
        history.append(ToolExecutionEvidence(
            "personal_task_update", True, "external_write", "reconcilable",
            evidence_id=request, action_receipts=receipts, operation_ref=request,
        ))
        return saved.item

    project = await mutate("parent", fields=ItemPatch(
        title="Project", kind="project", status="waiting" if change == "move" else "active",
    ))
    due = datetime.now().astimezone() + timedelta(hours=1)
    child = await mutate("child", fields=ItemPatch(
        title="Tea", parent_id=None if change == "move" else project.id, remind_at=due.isoformat(),
    ))
    assert PlanEvidence.for_dispatch(history, "")("reminder", child.id, ("child",))
    if change == "delete":
        await mutate("delete", "delete", item_id=project.id, expected_version=project.version, cascade=True)
    elif change in {"pause", "detach"}:
        if change == "detach":
            await mutate("detach", "update", item_id=child.id, expected_version=child.version, fields=ItemPatch(parent_id=None))
        await mutate("pause", "update", item_id=project.id, expected_version=project.version, fields=ItemPatch(status="waiting"))
    else:
        fields = ItemPatch(parent_id=project.id) if change == "move" else ItemPatch(title="Tea today")
        await mutate(change, "update", item_id=child.id, expected_version=child.version, fields=fields)
    scheduled = any(row.target_key == child.id for row in await scheduler.repository.list_schedules())
    assert scheduled == (change in {"rename", "detach"})
    restored = [ToolExecutionEvidence.from_dict(row.to_dict()) for row in history]
    proof = PlanEvidence.for_dispatch(restored, "")
    assert incomplete_operation(restored) == ("reminder_pending" if change == "move" else None)
    assert proof("task", child.id, ("child",)) == (change == "pause")
    assert proof("reminder", child.id, ("child",)) == scheduled
    assert not proof("reminder", child.id, (change,))


@pytest.mark.asyncio
async def test_replayed_task_rechecks_the_actual_schedule_definition(reminder_runtime):
    tasks, scheduler = reminder_runtime
    due = datetime.now().astimezone() + timedelta(hours=1)
    command = TaskMutation(action="create", request_id="first", fields=ItemPatch(title="Tea", remind_at=due.isoformat()))
    saved = await tasks.mutate("local_user", command, actor="user")
    (prior,) = [r for r in await scheduler.repository.list_schedules() if r.target_key == saved.item.id]
    await scheduler.schedule(replace(prior, enabled=False))
    replay = await tasks.mutate("local_user", command, actor="user")
    assert replay.replayed and not replay.reminders_pending
    assert (await scheduler.repository.get_schedule(prior.schedule_id)).same_configuration_as(prior)


@pytest.mark.asyncio
async def test_unrelated_registration_failure_cannot_disprove_current_reminder(
    reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    tasks, scheduler = reminder_runtime
    register = scheduler.schedule_once

    async def register_one(**kwargs):
        if kwargs["target_key"] == blocked.item.id:
            raise RuntimeError("Unrelated reminder could not be registered")
        return await register(**kwargs)

    later = datetime.now().astimezone() + timedelta(hours=1)
    blocked = await tasks.mutate("local_user", TaskMutation(
        action="create", request_id="other", fields=ItemPatch(title="Other", remind_at=later.isoformat()),
    ), actor="user")
    for row in await scheduler.repository.list_schedules():
        if row.target_key == blocked.item.id:
            await scheduler.unschedule(row.schedule_id)
    monkeypatch.setattr(scheduler, "schedule_once", register_one)
    result, now = await _run_reminder(runtime_paths_with_schema, "personal_task_update")
    (saved,) = [row for row in await scheduler.repository.list_schedules() if row.trigger.trigger_type is TriggerType.ONCE]
    assert saved.target_key != blocked.item.id and saved.trigger.config["run_at"] == now.timestamp() + 300
    assert result.succeeded and result.content == CONFIRMATION


@pytest.mark.asyncio
async def test_retime_existing_schedule_does_not_require_resending_prompt(reminder_runtime, runtime_paths_with_schema):
    _, scheduler = reminder_runtime
    actor = ScheduleActorContext(
        agent_id="chat_agent", user_id="local_user", session_id="session",
        workspace_path=str(runtime_paths_with_schema.base_dir.resolve()),
    )
    existing = await ScheduleManagementService(scheduler, actor).create_user_agent_task_schedule({
        "title": "喝水提醒", "trigger": {"trigger_type": "once", "config": {"run_at": int(time.time()) + 3600}},
        "target": {"prompt": "提醒用户：该喝水啦。"},
    })
    schedule_id = existing["schedule_id"]
    result, now = await _run_reminder(runtime_paths_with_schema, "schedule", schedule_id=schedule_id)
    saved = await scheduler.get_schedule(schedule_id)
    assert saved.trigger.config["run_at"] == now.timestamp() + 300


@pytest.mark.asyncio
async def test_default_session_workspace_scheduled_reminder_survives_real_dispatch(
    reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    import asyncio
    from functools import partial
    from magi.agent.background import BackgroundTaskManager, BackgroundTaskRunResult, BackgroundTaskStatus
    from magi.agent.scheduled_agent_task import UserAgentTaskScheduleContributor, verify_scheduled_scope
    from magi.api.routers import config as config_router
    from magi.api.routers.config_schemas import SystemConfigModel
    from magi.api.routers.messages_common import get_default_chat_workspace_path
    from magi.config.models import BackgroundTasksSettings

    _, scheduler = reminder_runtime
    paths = runtime_paths_with_schema
    monkeypatch.setenv("MAGI_HOME", str(paths.base_dir))
    monkeypatch.setattr(config_router, "_build_system_config", lambda mask_secrets=True: SystemConfigModel())
    # Simulate a pre-fix installation where chat-workspace does not yet exist before session creation.
    if paths.chat_workspace_dir.exists():
        paths.chat_workspace_dir.rmdir()
    session_workspace = get_default_chat_workspace_path()
    assert session_workspace == str(paths.chat_workspace_dir.resolve())
    assert paths.chat_workspace_dir.is_dir()

    executed = asyncio.Event()

    async def run_reminder_task(task, cancel_token):
        executed.set()
        return BackgroundTaskRunResult(
            status=BackgroundTaskStatus.SUCCEEDED,
            summary="该喝水啦。",
        )

    store = BackgroundTaskStore(db_path=str(paths.background_tasks_db_path))
    manager = BackgroundTaskManager(
        store=store,
        run_fn=run_reminder_task,
        settings=BackgroundTasksSettings(enabled=True),
    )
    manager.register_trigger_guard(
        "scheduled",
        partial(verify_scheduled_scope, read_schedule=scheduler.get_schedule),
    )
    contributor = UserAgentTaskScheduleContributor(manager)
    await contributor.register_schedules(scheduler)
    await manager.start()
    try:
        result, _ = await _run_reminder(paths, "schedule", execution_workspace=session_workspace)
        assert result.succeeded and result.content == CONFIRMATION
        schedules = await scheduler.repository.list_schedules(enabled_only=True)
        (scheduled,) = [row for row in schedules if row.trigger.trigger_type is TriggerType.ONCE]

        await dispatch_scheduled_job(scheduled.schedule_id)
        await asyncio.wait_for(executed.wait(), timeout=5.0)

        executions = await scheduler.repository.list_executions(schedule_id=scheduled.schedule_id)
        assert len(executions) == 1
        assert executions[0]["status"] == "success"
        assert executions[0]["result_message"] == "background_task_enqueued"
        tasks = await store.list_tasks()
        assert len(tasks) == 1
        assert tasks[0].spec.goal == "提醒用户：该喝水啦。"
        assert tasks[0].spec.workspace_path == session_workspace
    finally:
        await manager.stop()
    assert saved.target_payload == existing["target_payload"]
    assert not result.tool_failures and result.effects.applied == 1
    assert result.succeeded and result.content == CONFIRMATION


@pytest.mark.asyncio
async def test_registered_personal_reminder_reaches_the_notification_feed(
    reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    tasks, scheduler = reminder_runtime
    trace = resolve_runtime_trace_store()
    result, now = await _run_reminder(runtime_paths_with_schema, "personal_task_update")
    assert result.succeeded
    schedules = await scheduler.repository.list_schedules(enabled_only=True)
    (registration,) = [row for row in schedules if row.target_type is ScheduledTargetType.PERSONAL_TASK_REMINDER]
    notifications = get_notification_store()
    assert notifications.unread_count("local_user") == 0
    last = await trace.get_latest_notification_id()
    # Advance only the reminder handler's clock. The scheduler is paused in this test.
    monkeypatch.setattr("magi.bootstrap.personal_tasks.time", SimpleNamespace(time=lambda: now.timestamp() + 300))
    await dispatch_scheduled_job(registration.schedule_id)
    executions = await scheduler.repository.list_executions(schedule_id=registration.schedule_id)
    assert len(executions) == 1
    assert executions[0]["status"] == "success" and not executions[0]["manual"]
    assert executions[0]["result_message"] == "personal_reminder_delivered"
    row, = notifications.list_by_kind(user_id="local_user", kind="personal_task_reminder")
    assert row.title == "喝水" and notifications.unread_count("local_user") == 1
    item = (await tasks.store.get("local_user", registration.target_key)).item
    assert item.reminder_delivered_revision == item.reminder_revision == 1
    feed = await trace.read_notification_feed(after_id=last)
    assert [event.user_id for event in feed.events if event.channel == "user_notification_added"] == ["local_user"]


@pytest.mark.asyncio
async def test_confirmed_creation_survives_an_unfinished_plan(reminder_runtime, runtime_paths_with_schema):
    tasks, scheduler = reminder_runtime
    plan = apply_plan_mutation(
        None, session_id="session", run_id="turn", plan_id=None, expected_version=0, required=True, status=None,
        item_mutations=[{
            "content": "Verify the remaining step", "proof": "task", "status": "blocked",
            "blocked_reason": "The supplied task ID did not match.",
        }],
    )
    result, _ = await _run_reminder(runtime_paths_with_schema, "personal_task_update", plan=plan)
    assert result.partially_delivered and result.failure_reason == "plan_blocked"
    assert result.effects.applied == 1 and CONFIRMATION not in result.content
    assert "任务变更已保存" in result.content and "提醒已注册" in result.content
    assert (await tasks.store.query("local_user", view="all")).total == 1
    assert len([row for row in await scheduler.repository.list_schedules(enabled_only=True)
                if row.trigger.trigger_type is TriggerType.ONCE]) == 1


@pytest.mark.asyncio
async def test_rejected_proposal_does_not_own_a_second_reminder(reminder_runtime, runtime_paths_with_schema):
    _, scheduler = reminder_runtime
    result, now = await _run_reminder(runtime_paths_with_schema, "schedule", rejected_first=True)
    assert [row["error_code"] for row in result.tool_failures] == ["INVALID_PARAMETERS"]
    assert result.succeeded and result.effects.applied == 1
    rows = await scheduler.repository.list_schedules(enabled_only=True)
    (saved,) = [row for row in rows if row.trigger.trigger_type is TriggerType.ONCE]
    assert saved.trigger.config["run_at"] == now.timestamp() + 300


@pytest.mark.asyncio
async def test_default_session_workspace_scheduled_reminder_survives_real_dispatch(
    reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    import asyncio
    from functools import partial
    from magi.agent.background import BackgroundTaskManager, BackgroundTaskRunResult, BackgroundTaskStatus
    from magi.agent.scheduled_agent_task import UserAgentTaskScheduleContributor, verify_scheduled_scope
    from magi.api.routers import config as config_router
    from magi.api.routers.config_schemas import SystemConfigModel
    from magi.api.routers.messages_common import get_default_chat_workspace_path
    from magi.config.models import BackgroundTasksSettings

    _, scheduler = reminder_runtime
    paths = runtime_paths_with_schema
    monkeypatch.setenv("MAGI_HOME", str(paths.base_dir))
    monkeypatch.setattr(config_router, "_build_system_config", lambda mask_secrets=True: SystemConfigModel())
    # Simulate a pre-fix installation where chat-workspace does not yet exist before session creation.
    if paths.chat_workspace_dir.exists():
        paths.chat_workspace_dir.rmdir()
    session_workspace = get_default_chat_workspace_path()
    assert session_workspace == str(paths.chat_workspace_dir.resolve())
    assert paths.chat_workspace_dir.is_dir()

    executed = asyncio.Event()

    async def run_reminder_task(task, cancel_token):
        executed.set()
        return BackgroundTaskRunResult(
            status=BackgroundTaskStatus.SUCCEEDED,
            summary="该喝水啦。",
        )

    store = BackgroundTaskStore(db_path=str(paths.background_tasks_db_path))
    manager = BackgroundTaskManager(
        store=store,
        run_fn=run_reminder_task,
        settings=BackgroundTasksSettings(enabled=True),
    )
    manager.register_trigger_guard(
        "scheduled",
        partial(verify_scheduled_scope, read_schedule=scheduler.get_schedule),
    )
    contributor = UserAgentTaskScheduleContributor(manager)
    await contributor.register_schedules(scheduler)
    await manager.start()
    try:
        result, _ = await _run_reminder(paths, "schedule", execution_workspace=session_workspace)
        assert result.succeeded and result.content == CONFIRMATION
        schedules = await scheduler.repository.list_schedules(enabled_only=True)
        (scheduled,) = [row for row in schedules if row.trigger.trigger_type is TriggerType.ONCE]

        await dispatch_scheduled_job(scheduled.schedule_id)
        await asyncio.wait_for(executed.wait(), timeout=5.0)

        executions = await scheduler.repository.list_executions(schedule_id=scheduled.schedule_id)
        assert len(executions) == 1
        assert executions[0]["status"] == "success"
        assert executions[0]["result_message"] == "background_task_enqueued"
        tasks = await store.list_tasks()
        assert len(tasks) == 1
        assert tasks[0].spec.goal == "提醒用户：该喝水啦。"
        assert tasks[0].spec.workspace_path == session_workspace
    finally:
        await manager.stop()
