from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from magi.agent.background.contracts import BackgroundTaskTriggerSource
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
            "selected_tools": ["memory_query"],
            "user_id": "user-1",
            "session_id": "session-1",
            "workspace_path": "D:/code/magi",
            "timeout_seconds": 900,
            "max_iterations": 12,
        },
        metadata={
            "display_name": "Project summary", "owner_kind": "agent_created",
            "user_id": "user-1", "session_id": "session-1",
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


def test_build_background_spec_from_schedule() -> None:
    spec = build_background_spec_from_schedule(_context())

    assert spec.user_id == "user-1"
    assert spec.session_id == "session-1"
    assert spec.origin_turn_id == "agent-task:test"
    assert spec.title == "Project summary"
    assert spec.goal == "Summarize project state."
    assert spec.selected_tools == ["memory_query"]
    assert spec.workspace_path == "D:/code/magi"
    assert spec.timeout_seconds == 900
    assert spec.max_iterations == 12
    assert spec.trigger_source is BackgroundTaskTriggerSource.SCHEDULE
    # ADR-0004 P3: scheduler also speaks RunTrigger (additive, alongside the
    # legacy trigger_source enum).
    assert spec.trigger is not None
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

        async def run_user_agent_effect(self, data_generation, operation):
            admitted_generations.append(data_generation)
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
    from magi.tools.builtin import schedule_tool
    from magi.tools.schema import ToolExecutionContext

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
        definition.target_payload["workspace_path"] = str(tmp_path.resolve())
        await previous.schedule(definition)
    finally:
        await previous.stop()
    scheduler = SchedulerService(
        db_path=path, runtime_dir=tmp_path,
        target_ready=lambda target: schedule_readiness.schedule_target_ready(context, target),
    )
    contributor = UserAgentTaskScheduleContributor(manager)
    await contributor.register_schedules(scheduler)
    monkeypatch.setattr(schedule_tool, "require_scheduler_service", lambda: scheduler)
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
        command = await schedule_tool.ScheduleTool().execute(
            {"action": "run", "schedule_id": current.schedule_id},
            ToolExecutionContext(agent_id="agent", workspace=current.target_payload["workspace_path"],
                                 env_vars={"user_id": "user-1", "session_id": "session-1"}),
        )
        assert not command.success and command.error == "capability_unavailable"
        assert not await scheduler.repository.list_executions(schedule_id=current.schedule_id)
        result = await contributor._handle_user_agent_task(_context())
        assert not result.success and result.message == "background_task_unavailable"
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
