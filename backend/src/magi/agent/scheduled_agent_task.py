"""Scheduler integration for user-created agent task schedules."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..core.tool_scope import scheduled_reads
from ..identity import CANONICAL_LOCAL_USER
from ..scheduler.management import AgentTaskTarget, ScheduleActorContext

from ..scheduler.contracts import (
    ScheduleConflictError,
    ScheduleDefinition,
    TriggerType,
    ScheduleTargetUnavailableError,
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
)
from ..scheduler.service import SchedulerService
from magi_plugin_sdk.run_trigger import RunTrigger

from .background import BackgroundTaskAdmissionBlockedError
from .background.contracts import BackgroundTask, BackgroundTaskSpec, BackgroundTaskTriggerSource, ScheduledTaskActive


ScheduleReader = Callable[[str], Awaitable[ScheduleDefinition | None]]


async def verify_scheduled_scope(task: BackgroundTask, *, read_schedule: ScheduleReader) -> None:
    """Revalidate the live recurring instruction and its host-selected directory."""
    spec = task.spec
    trigger = spec.trigger
    if (
        not trigger or trigger.requester != spec.user_id or trigger.correlation != [spec.origin_turn_id]
        or spec.execution_preset != "scheduled" or spec.allow_memory_lookup
        or bool(spec.session_id) != bool(spec.workspace_path)
        or (not spec.session_id and spec.user_id != CANONICAL_LOCAL_USER)
    ):
        raise PermissionError("Invalid scheduled execution scope")
    # A one-shot schedule is consumed in the enqueue transaction's settlement.
    # Recurring work still belongs to the current, enabled schedule revision.
    if trigger.payload.get("cadence") != TriggerType.ONCE.value:
        current = await read_schedule(spec.origin_turn_id)
        if (
            current is None or not current.enabled or current.target_type is not ScheduledTargetType.USER_AGENT_TASK
            or _spec_for_schedule(current, spec.run_id) != spec
        ):
            raise PermissionError("The scheduled instruction has changed or expired")
    if spec.workspace_path:
        root = Path(spec.workspace_path)
        if not await asyncio.to_thread(lambda: root.is_dir() and str(root.resolve()) == str(root)):
            raise PermissionError("The scheduled workspace has changed")


def build_background_spec_from_schedule(context: ScheduledExecutionContext) -> BackgroundTaskSpec:
    """Build a read-only scheduled run from a trusted origin and a typed payload."""
    return _spec_for_schedule(context.schedule, uuid4().hex)


def _spec_for_schedule(schedule: ScheduleDefinition, run_id: str) -> BackgroundTaskSpec:
    if schedule.target_type is not ScheduledTargetType.USER_AGENT_TASK or not schedule.enabled:
        raise ValueError("An active agent schedule is required")
    origin = ScheduleActorContext.origin(schedule)
    target = AgentTaskTarget.parse(schedule.target_payload)
    prompt = target.prompt
    user_id = origin.user_id if origin else CANONICAL_LOCAL_USER
    title = target.title or schedule.metadata.get("display_name")
    return BackgroundTaskSpec(
        run_id=run_id,
        user_id=user_id,
        session_id=origin.session_id if origin else "",
        origin_turn_id=schedule.schedule_id,
        title=title.strip() if isinstance(title, str) and title.strip() else prompt.splitlines()[0][:80],
        goal=prompt,
        selected_tools=scheduled_reads(target.selected_tools),
        workspace_path=origin.workspace_path if origin else None,
        execution_preset="scheduled",
        allow_memory_lookup=False,
        trigger_source=BackgroundTaskTriggerSource.SCHEDULE,
        trigger=RunTrigger(
            trigger_type="scheduled",
            source_channel="scheduler",
            requester=user_id,
            priority="background",
            correlation=[schedule.schedule_id],
            payload={"cadence": schedule.trigger.trigger_type.value, "revision": schedule.revision},
        ),
        max_iterations=target.max_iterations,
        timeout_seconds=target.timeout_seconds,
    )


class UserAgentTaskScheduleContributor:
    """Registers the user-agent-task scheduler handler."""

    def __init__(self, background_task_manager: Any) -> None:
        self._background_task_manager = background_task_manager
        self._scheduler: SchedulerService | None = None

    async def register_schedules(self, scheduler: SchedulerService) -> None:
        self._scheduler = scheduler
        scheduler.register_handler(ScheduledTargetType.USER_AGENT_TASK, self._handle_user_agent_task)

    async def unregister_schedules(self, scheduler: SchedulerService) -> None:
        _ = scheduler
        self._scheduler = None

    async def _handle_user_agent_task(
        self,
        context: ScheduledExecutionContext,
    ) -> ScheduledExecutionResult:
        scheduler = self._scheduler
        if scheduler is None:
            raise ScheduleTargetUnavailableError("User agent task scheduler is not registered")
        spec = build_background_spec_from_schedule(context)

        async def enqueue() -> Any:
            return await self._background_task_manager.enqueue(spec)

        try:
            task = await scheduler.run_user_agent_effect(context, enqueue)
        except ScheduledTaskActive as active:
            return ScheduledExecutionResult(
                success=True, message="background_task_active",
                stats={"background_task_id": active.task_id, "coalesced": True},
            )
        except ScheduleConflictError:
            return ScheduledExecutionResult(success=False, message="schedule_changed")
        except BackgroundTaskAdmissionBlockedError as exc:
            if not self._background_task_manager.accepting_work:
                raise ScheduleTargetUnavailableError("Background work is unavailable") from exc
            return ScheduledExecutionResult(success=False, message="background_task_unavailable")
        return ScheduledExecutionResult(
            success=True,
            message="background_task_enqueued",
            stats={"background_task_id": task.task_id},
        )
