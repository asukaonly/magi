from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.agent.scheduled_agent_task import (
    UserAgentTaskScheduleContributor,
    build_background_spec_from_schedule,
)
from magi.scheduler import (
    ScheduleDefinition,
    ScheduledExecutionContext,
    ScheduledTargetState,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
)


def _context() -> ScheduledExecutionContext:
    schedule = ScheduleDefinition(
        schedule_id="agent-task:test",
        target_type=ScheduledTargetType.USER_AGENT_TASK,
        target_key="agent-task:test",
        trigger=TriggerDefinition(TriggerType.INTERVAL, {"seconds": 300}),
        target_payload={
            "prompt": "Summarize project state.",
            "title": "Project summary",
            "selected_tools": ["file_read"],
            "timeout_seconds": 900,
            "max_iterations": 12,
        },
        metadata={
            "display_name": "Project summary", "owner_kind": "agent_created",
            "user_id": "user-1", "session_id": "session-1",
            "created_by_agent": "chat", "workspace_path": "D:/code/magi",
        },
    )
    return ScheduledExecutionContext(
        schedule=schedule,
        target_state=ScheduledTargetState(
            target_type=ScheduledTargetType.USER_AGENT_TASK,
            target_key="agent-task:test",
        ),
        runtime_dir=Path("."),
        triggered_at=1.0,
    )


def test_a_schedule_without_a_step_request_preserves_the_root_policy():
    from magi.agent.background import BackgroundTaskSpec

    context = _context()
    context.schedule.target_payload.pop("max_iterations")
    spec = build_background_spec_from_schedule(context)
    assert spec.max_iterations is None
    assert BackgroundTaskSpec.from_dict(spec.to_dict()).max_iterations is None


def test_build_background_spec_from_schedule() -> None:
    spec = build_background_spec_from_schedule(_context())

    assert spec.user_id == "user-1"
    assert spec.session_id == "session-1"
    assert spec.origin_turn_id == "agent-task:test"
    assert spec.title == "Project summary"
    assert spec.goal == "Summarize project state."
    assert spec.selected_tools == ["file_read"]
    assert not spec.allow_memory_lookup and spec.execution_preset == "scheduled"
    assert spec.workspace_path == "D:/code/magi"
    assert spec.timeout_seconds == 900
    assert spec.max_iterations == 12
    assert spec.trigger.trigger_type == "scheduled"
    assert spec.trigger.requester == "user-1"
    assert spec.trigger.correlation == ["agent-task:test"]


@pytest.mark.asyncio
async def test_user_agent_task_contributor_enqueues_background_task() -> None:
    enqueued = []
    admitted_generations = []

    class FakeBackgroundManager:
        async def enqueue(self, spec):
            enqueued.append(spec)
            return SimpleNamespace(task_id="bg_123")

    class FakeScheduler:
        def register_handler(self, target_type, handler):
            assert target_type is ScheduledTargetType.USER_AGENT_TASK
            self.handler = handler

        async def run_user_agent_effect(self, context, operation):
            admitted_generations.append(context.data_generation)
            return await operation()

    contributor = UserAgentTaskScheduleContributor(FakeBackgroundManager())
    scheduler = FakeScheduler()
    await contributor.register_schedules(scheduler)  # type: ignore[arg-type]
    result = await scheduler.handler(_context())

    assert result.success is True
    assert result.message == "background_task_enqueued"
    assert result.stats == {"background_task_id": "bg_123"}
    assert admitted_generations == [0]
    assert len(enqueued) == 1
    assert enqueued[0].goal == "Summarize project state."


@pytest.mark.parametrize("invalid", [True, 0, -1, 1.5])
def test_schedule_does_not_coerce_an_invalid_timeout(invalid):
    context = _context()
    context.schedule.target_payload["timeout_seconds"] = invalid
    with pytest.raises(ValueError, match="positive integer"):
        build_background_spec_from_schedule(context)


@pytest.mark.asyncio
async def test_disabled_background_gates_agent_schedules_without_blocking_reminders(
    tmp_path, monkeypatch, runtime_paths_with_schema,
):
    from dataclasses import replace
    from unittest.mock import AsyncMock
    from magi.agent.background import BackgroundTaskManager, BackgroundTaskStore
    from magi.bootstrap import schedule_readiness
    from magi.config.models import BackgroundTasksSettings
    from magi.scheduler.contracts import ScheduleConflictError, ScheduledExecutionResult
    from magi.scheduler.service import SchedulerService
    from _shared.capability_tools import invoke_tool
    from magi.tools import schedule_context
    from magi.tools.builtin.schedule_tool import ScheduleTool
    from magi.core.tool_context import ToolExecutionContext

    manager = BackgroundTaskManager(
        store=BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)),
        run_fn=AsyncMock(), settings=BackgroundTasksSettings(enabled=False),
    )
    context = SimpleNamespace(agent_runtime=SimpleNamespace(background_task_manager=manager))
    monkeypatch.setattr(schedule_readiness, "get_container", lambda: SimpleNamespace(
        runtime_orchestrator=lambda: SimpleNamespace(is_ready=lambda module: True),
    ))
    path = tmp_path / "scheduler.db"
    previous = SchedulerService(db_path=path, runtime_dir=tmp_path)
    await previous.start(paused=True)
    try:
        definition = _context().schedule
        definition.metadata["workspace_path"] = str(tmp_path.resolve())
        await previous.schedule(definition)
    finally:
        await previous.stop()
    scheduler = SchedulerService(
        db_path=path, runtime_dir=tmp_path,
        target_ready=lambda target: schedule_readiness.schedule_target_ready(context, target),
    )
    contributor = UserAgentTaskScheduleContributor(manager)
    await contributor.register_schedules(scheduler)
    monkeypatch.setattr(schedule_context, "require_scheduler_service", lambda: scheduler)
    await manager.start()
    await scheduler.start(paused=True)
    try:
        await scheduler.refresh_availability()
        current = await scheduler.get_schedule(definition.schedule_id)
        assert await scheduler.get_schedule_availability(current) == "unavailable"
        assert scheduler._scheduler.get_job(current.job_id).next_run_time is None
        with pytest.raises(ScheduleConflictError):
            await scheduler.schedule(replace(definition, schedule_id="new"), create_only=True)
        assert await scheduler.get_schedule("new") is None
        command = await invoke_tool(ScheduleTool(),
            {"action": "run", "schedule_id": current.schedule_id},
            ToolExecutionContext(agent_id="agent", workspace=current.metadata["workspace_path"],
                                 env_vars={"user_id": "user-1", "session_id": "session-1"}),
        )
        assert not command.success and command.error == "capability_unavailable"
        assert not await scheduler.repository.list_executions(schedule_id=current.schedule_id)
        from magi.scheduler.contracts import ScheduleTargetUnavailableError
        with pytest.raises(ScheduleTargetUnavailableError):
            await contributor._handle_user_agent_task(replace(_context(), schedule=current))
        disabled = await scheduler.schedule(replace(current, enabled=False))
        with pytest.raises(ScheduleConflictError):
            await scheduler.schedule(replace(disabled, enabled=True))
        assert not (await scheduler.get_schedule(current.schedule_id)).enabled
        target = ScheduledTargetType.PERSONAL_TASK_REMINDER
        reminder = AsyncMock(return_value=ScheduledExecutionResult(success=True))
        scheduler.register_handler(target, reminder)
        await scheduler.schedule(replace(definition, schedule_id="remind", target_type=target, target_key="remind"))
        assert (await scheduler.execute_schedule("remind", manual=True)).success
        reminder.assert_awaited_once()
    finally:
        await scheduler.stop()
        await manager.stop()


@pytest.mark.parametrize("field", ["user_id", "session_id", "workspace_path", "allow_memory_lookup"])
def test_mutable_schedule_target_cannot_convey_authority(field):
    context = _context()
    context.schedule.target_payload[field] = "foreign"
    with pytest.raises(PermissionError, match="Execution scope"):
        build_background_spec_from_schedule(context)


@pytest.mark.parametrize("field, invalid", [
    ("max_iterations", 0), ("max_iterations", -2), ("max_iterations", True), ("max_iterations", "2"),
    ("selected_tools", ["memory_query"]), ("selected_tools", ["bash"]), ("selected_tools", "file_read"),
])
def test_invalid_scheduled_controls_are_rejected(field, invalid):
    context = _context()
    context.schedule.target_payload[field] = invalid
    with pytest.raises(ValueError):
        build_background_spec_from_schedule(context)


@pytest.mark.asyncio
async def test_desktop_schedule_never_inherits_a_conversation():
    from magi.agent.background import BackgroundTask
    from magi.agent.scheduled_agent_task import verify_scheduled_scope
    from magi.identity import CANONICAL_LOCAL_USER

    context = _context()
    context.schedule.metadata = {"target_kind": "agent_task", "display_name": "Desktop"}
    spec = build_background_spec_from_schedule(context)
    assert spec.user_id == CANONICAL_LOCAL_USER
    assert not spec.session_id and not spec.allow_memory_lookup and not spec.workspace_path
    task = BackgroundTask.new(spec)
    await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))
    task.spec.session_id = "forged"
    with pytest.raises(PermissionError):
        await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))


@pytest.mark.asyncio
async def test_scheduled_workspace_is_checked_again_after_persistence(tmp_path):
    from magi.agent.background import BackgroundTask, BackgroundTaskSpec
    from magi.agent.scheduled_agent_task import verify_scheduled_scope

    root = tmp_path.resolve() / "workspace"
    root.mkdir()
    context = _context()
    context.schedule.metadata["workspace_path"] = str(root)
    spec = build_background_spec_from_schedule(context)
    task = BackgroundTask.new(BackgroundTaskSpec.from_dict(spec.to_dict()))
    await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))
    root.rename(tmp_path / "moved")
    try:
        root.symlink_to(tmp_path / "moved", target_is_directory=True)
    except OSError:
        pass
    with pytest.raises(PermissionError):
        await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))


@pytest.mark.asyncio
async def test_non_workspace_scheduled_reminder_omits_workspace_and_survives_deleted_dir(tmp_path):
    from magi.agent.background import BackgroundTask, BackgroundTaskSpec
    from magi.agent.scheduled_agent_task import verify_scheduled_scope

    missing = tmp_path.resolve() / "deleted-workspace"
    context = _context()
    context.schedule.target_payload["selected_tools"] = []
    context.schedule.metadata["workspace_path"] = str(missing)
    spec = build_background_spec_from_schedule(context)
    assert spec.workspace_path is None
    task = BackgroundTask.new(BackgroundTaskSpec.from_dict(spec.to_dict()))
    await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))

    # Tampering to attach a workspace or a file tool without matching scope is rejected.
    task.spec.workspace_path = str(tmp_path.resolve())
    with pytest.raises(PermissionError):
        await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))
    task.spec.workspace_path = None
    task.spec.selected_tools = ["file_read"]
    with pytest.raises(PermissionError):
        await verify_scheduled_scope(task, read_schedule=AsyncMock(return_value=context.schedule))


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before_enqueue", "after_enqueue"])
async def test_edit_at_same_firing_time_survives_previous_attempt(tmp_path, when):
    import time
    from dataclasses import replace
    from magi.scheduler.service import SchedulerService

    service = SchedulerService(db_path=tmp_path / "scheduler.db", runtime_dir=tmp_path)
    admitted = []

    class Jobs:
        async def enqueue(self, spec):
            admitted.append(spec.goal)
            return SimpleNamespace(task_id="bg-1")

    contributor = UserAgentTaskScheduleContributor(Jobs())
    await contributor.register_schedules(service)
    initial = _context().schedule
    initial.trigger = TriggerDefinition(TriggerType.ONCE, {"run_at": time.time() + 90})
    initial.metadata["workspace_path"] = str(tmp_path.resolve())

    async def with_edit(context):
        async def change_prompt():
            current = context.schedule
            await service.schedule(replace(
                current, target_payload={**current.target_payload, "prompt": "Use the revised instructions."},
            ), expected_revision=current.revision)

        if when == "before_enqueue":
            await change_prompt()
        result = await contributor._handle_user_agent_task(context)
        if when == "after_enqueue":
            await change_prompt()
        return result

    service.register_handler(ScheduledTargetType.USER_AGENT_TASK, with_edit)
    await service.start(paused=True)
    try:
        scheduled = await service.schedule(initial)
        result = await service.execute_schedule(scheduled.schedule_id)
        assert admitted == (["Summarize project state."] if when == "after_enqueue" else [])
        assert result.success == (when == "after_enqueue")
        replacement = await service.get_schedule(scheduled.schedule_id)
        assert replacement is not None and replacement.revision != scheduled.revision
        assert replacement.target_payload["prompt"] == "Use the revised instructions."
        assert service._scheduler.get_job(scheduled.schedule_id) is not None
    finally:
        await service.stop()

@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["pending", "running", "suspended_waiting_user", "cancelling"])
async def test_concurrent_ticks_coalesce_until_prior_work_settles(runtime_paths_with_schema, phase):
    import asyncio
    from magi.agent.background import BackgroundTask, BackgroundTaskStatus, BackgroundTaskStore

    path = str(runtime_paths_with_schema.background_tasks_db_path)
    store = BackgroundTaskStore(db_path=path)

    class Queue:
        async def enqueue(self, spec):
            task = BackgroundTask.new(spec)
            await BackgroundTaskStore(db_path=path).create_pending_group(
                [task], cancel_token=None, on_committing=None,
            )
            return task

    class Scheduler:
        def register_handler(self, _target, handler):
            self.handler = handler

        async def run_user_agent_effect(self, context, operation):
            return await operation()

    scheduler = Scheduler()
    await UserAgentTaskScheduleContributor(Queue()).register_schedules(scheduler)
    first, duplicate = await asyncio.gather(scheduler.handler(_context()), scheduler.handler(_context()))
    assert {first.message, duplicate.message} == {"background_task_active", "background_task_enqueued"}
    task_id = first.stats["background_task_id"]
    assert task_id == duplicate.stats["background_task_id"]
    (task,) = await store.list_tasks()
    task.status = BackgroundTaskStatus(phase)
    await store.update_task(task)
    repeated = await scheduler.handler(_context())
    assert repeated.stats == {"background_task_id": task_id, "coalesced": True}
    assert len(await store.list_tasks()) == 1

    task.status = BackgroundTaskStatus.PARTIAL
    await store.update_task(task)
    next_run = await scheduler.handler(_context())
    assert next_run.stats["background_task_id"] != task_id
    assert len(await store.list_tasks()) == 2

@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["deleted", "paused", "edited", "revision", "tampered", "missing_cadence", "once"])
async def test_persisted_schedule_authority_follows_live_instruction(change):
    from magi.agent.background import BackgroundTask, BackgroundTaskSpec
    from magi.agent.background.authorization import DispatchAuthority
    from magi.agent.scheduled_agent_task import verify_scheduled_scope

    context = _context()
    schedule = context.schedule
    schedule.metadata = {"target_kind": "agent_task"}
    schedule.revision = 4.25
    if change == "once":
        schedule.trigger = TriggerDefinition(TriggerType.ONCE, {"run_at": 1})
    reader = AsyncMock(return_value=schedule)

    async def check(task):
        await verify_scheduled_scope(task, read_schedule=reader)

    authority = DispatchAuthority()
    authority.register("scheduled", check)
    admitted = BackgroundTask.new(build_background_spec_from_schedule(context))
    grant = await authority.admit(admitted)
    task = BackgroundTask.new(BackgroundTaskSpec.from_dict(admitted.spec.to_dict()))
    authority.bind(task, grant=grant)
    await task.spec.verify_access()
    if change in {"deleted", "once"}:
        reader.return_value = None
    elif change == "paused":
        schedule.enabled = False
    elif change == "edited":
        schedule.target_payload["prompt"] = "New instruction"
    elif change == "revision":
        schedule.revision += 1
    elif change == "tampered":
        task.spec.selected_tools = ["web_search"]
    else:
        task.spec.trigger.payload.clear()
    if change == "once":
        await task.spec.verify_access()
        reader.assert_not_awaited()
    else:
        with pytest.raises(PermissionError):
            await task.spec.verify_access()


@pytest.mark.asyncio
async def test_automatic_workspace_dispatch_failure_emits_alert_while_manual_run_does_not(
    tmp_path, runtime_paths_with_schema, monkeypatch,
):
    from functools import partial
    from magi.agent.background import BackgroundTaskManager, BackgroundTaskStore
    from magi.agent.scheduled_agent_task import verify_scheduled_scope
    from magi.config.models import BackgroundTasksSettings
    from magi.notifications.store import NotificationStore
    from magi.runtime_trace.store import RuntimeTraceStore
    from magi.scheduler.service import SchedulerService

    paths = runtime_paths_with_schema
    notif_store = NotificationStore(paths.runtime_trace_db_path)
    notif_store.ensure_schema()
    trace = RuntimeTraceStore(db_path=str(paths.runtime_trace_db_path))
    await trace.initialize()
    monkeypatch.setattr("magi.notifications.actions.get_notification_store", lambda: notif_store)
    monkeypatch.setattr("magi.runtime_trace.provider.resolve_runtime_trace_store", lambda: trace)

    workspace = tmp_path.resolve() / "project"
    workspace.mkdir()
    scheduler = SchedulerService(db_path=paths.scheduler_db_path, runtime_dir=paths.runtime_dir)
    manager = BackgroundTaskManager(
        store=BackgroundTaskStore(db_path=str(paths.background_tasks_db_path)),
        run_fn=AsyncMock(),
        settings=BackgroundTasksSettings(enabled=True),
    )
    manager.register_trigger_guard(
        "scheduled",
        partial(verify_scheduled_scope, read_schedule=scheduler.get_schedule),
    )
    contributor = UserAgentTaskScheduleContributor(manager)
    await contributor.register_schedules(scheduler)
    await manager.start()
    await scheduler.start(paused=True)
    try:
        definition = _context().schedule
        definition.metadata["workspace_path"] = str(workspace)
        saved = await scheduler.schedule(definition)
        workspace.rmdir()

        # Manual execution propagates error directly without emitting a redundant inbox alert.
        with pytest.raises(PermissionError, match="workspace has changed"):
            await scheduler.execute_schedule(saved.schedule_id, manual=True)
        assert notif_store.list_for_user("user-1") == []

        # Automatic firing records the failure and publishes a safe, localized inbox alert.
        with pytest.raises(PermissionError, match="workspace has changed"):
            await scheduler.execute_schedule(saved.schedule_id)
        rows = notif_store.list_for_user("user-1")
        assert len(rows) == 1
        assert rows[0].kind == "background_task_finished"
        assert "Project summary" in rows[0].body
        assert str(workspace) not in rows[0].body
        assert notif_store.unread_count("user-1") == 1
    finally:
        await scheduler.stop()
        await manager.stop()
        await trace.shutdown()
