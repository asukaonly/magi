"""Unified APScheduler-backed runtime service."""

from __future__ import annotations

import asyncio
import dataclasses
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable, Literal, TypeVar
from zoneinfo import ZoneInfo

from apscheduler.jobstores.base import JobLookupError
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import create_engine, event

from ..core.async_cleanup import finish_cleanup
from ..core.container import get_container
from ..core.task_limits import DEFAULT_BACKGROUND_TASK_TIMEOUT_SECONDS
from ..core.logger import get_logger
from ..core.model_priority import LLMRequestPriority, model_priority_scope
from .contracts import (
    ScheduleDefinition,
    ScheduleConflictError,
    ScheduleReadbackError,
    ScheduleTargetUnavailableError,
    interval_cadence_hash,
    schedule_creation_fingerprint,
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
    TriggerDefinition,
    TriggerType,
)
from .engine import ResilientBackgroundScheduler, RuntimeLoopExecutor
from .repository import ScheduleRepository

logger = get_logger("magi.scheduler.service")

ScheduleHandler = Callable[[ScheduledExecutionContext], Awaitable[ScheduledExecutionResult]]
_T = TypeVar("_T")
_BUSY_ONCE_RETRY_METADATA_KEY = "_busy_once_retry_count"
_BUSY_ONCE_MAX_RETRY_DELAY_SECONDS = 30.0


class SchedulerDataClearInProgressError(RuntimeError):
    """Raised when scheduler work crosses a data-clear boundary."""


@dataclasses.dataclass(slots=True)
class _ExecutionPrep:
    """Shared output of the prep phase between sync + async execute paths.

    Busy targets keep the exact schedule snapshot for a guarded retry.
    Other early results carry no schedule and cannot mutate the job.
    """

    early_result: ScheduledExecutionResult | None = None
    schedule: ScheduleDefinition | None = None
    state: Any = None
    execution_id: str = ""
    effective_manual: bool = False
    started_at: float = 0.0
    data_generation: int = 0


async def dispatch_scheduled_job(schedule_id: str) -> None:
    """Module-level APScheduler entrypoint for persisted jobs."""

    try:
        service = _get_scheduler_service()
    except RuntimeError:
        return
    await service.execute_schedule(schedule_id)


def _get_scheduler_service():
    provider = get_container().scheduler_service
    instance = provider()
    if instance is None:
        raise RuntimeError("scheduler_service binding is not initialized")
    if type(instance).__name__ == "object" and not provider.overridden:
        raise RuntimeError("scheduler_service binding is not initialized")
    return instance


class SchedulerService:
    """Unified scheduler facade over APScheduler and repository state."""

    def __init__(
        self,
        *,
        db_path: str | Path,
        runtime_dir: str | Path,
        repository: ScheduleRepository | None = None,
        target_ready: Callable[[ScheduledTargetType], bool] | None = None,
        agent_timeout_seconds: int = DEFAULT_BACKGROUND_TASK_TIMEOUT_SECONDS,
    ) -> None:
        if agent_timeout_seconds <= 0:
            raise ValueError("Scheduled task timeout must be positive")
        self._agent_timeout = agent_timeout_seconds
        self._target_ready = target_ready or (lambda _target: True)
        self._db_path = Path(db_path).expanduser()
        self._runtime_dir = Path(runtime_dir).expanduser()
        self._repository = repository or ScheduleRepository(self._db_path)
        self._handlers: dict[ScheduledTargetType, ScheduleHandler] = {}
        self._schedule_lock = asyncio.Lock()
        self._data_clear_lock = asyncio.Lock()
        self._data_clear_active = False
        self._data_generation = 0
        self._active_user_execution_tasks: set[asyncio.Task[Any]] = set()
        self._execution_tasks: set[asyncio.Task[Any]] = set()
        self._jobstore_engine = create_engine(
            f"sqlite:///{self._db_path}",
            connect_args={"timeout": 30, "check_same_thread": False},
        )

        @event.listens_for(self._jobstore_engine, "connect")
        def _configure_sqlite(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA busy_timeout = 30000")
            cursor.close()

        self._executor: RuntimeLoopExecutor | None = None
        self._scheduler = ResilientBackgroundScheduler(
            jobstores={"default": SQLAlchemyJobStore(engine=self._jobstore_engine)},
            timezone=ZoneInfo("UTC"),
        )
        self._interval_deadlines: dict[str, float] = {}
        self._persisted_interval_deadlines: dict[str, float] = {}
        self._checkpointed = False
        self._running = False
        self._active = False
        self._stopping = False

    @property
    def repository(self) -> ScheduleRepository:
        return self._repository

    async def start(self, *, paused: bool = False) -> None:
        if self._running:
            return
        await self._repository.initialize()
        await self._repository.reset_running_flags()
        self._interval_deadlines = await self._repository.load_interval_deadlines()
        self._persisted_interval_deadlines = dict(self._interval_deadlines)
        self._checkpointed = False
        try:
            await finish_cleanup(self._start_engine(paused=paused))
        except BaseException:
            if self._running:
                await self.stop()
            raise

    async def _start_engine(self, *, paused: bool) -> None:
        self._executor = RuntimeLoopExecutor(asyncio.get_running_loop())
        await self._scheduler_call(self._scheduler.add_executor, self._executor, "default")
        await self._scheduler_call(self._scheduler.start, paused=True)
        self._running = True
        await self._restore_persisted_jobs()
        if not paused:
            await self.activate()

    async def activate(self) -> None:
        """Allow persisted jobs to run under their target readiness gates."""
        if not self._running or self._stopping:
            raise RuntimeError("Scheduler service is not started")
        if self._active:
            return
        await self._scheduler_call(self._scheduler.resume)
        self._active = True

    async def checkpoint_intervals_for_shutdown(self) -> None:
        """Capture recurring deadlines before contributors remove their schedules."""
        async with self._schedule_lock:
            if not self._running or self._checkpointed:
                return
            await self._scheduler_call(self._scheduler.pause)
            self._active = False
            schedules = await self._repository.list_schedules(enabled_only=True)
            jobs = {job.id: job.next_run_time for job in await self._scheduler_call(self._scheduler.get_jobs)}
            deadlines = dict(self._interval_deadlines)
            for schedule in schedules:
                key = interval_cadence_hash(schedule)
                if key is None:
                    continue
                next_run = jobs.get(schedule.job_id or schedule.schedule_id)
                if next_run is not None:
                    deadlines[key] = next_run.timestamp()
            await self._repository.save_interval_deadlines(deadlines)
            self._checkpointed = True

    async def stop(self) -> None:
        if not self._running:
            return
        await finish_cleanup(self._stop_engine())

    async def _stop_engine(self) -> None:
        async with self._data_clear_lock:
            self._stopping = True
        await self._scheduler_call(self._scheduler.shutdown, wait=False)
        if self._executor is not None:
            await self._executor.drain()
        tasks = list(self._execution_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self._scheduler_call(self._scheduler.remove_executor, "default", shutdown=False)
        await self._scheduler_call(self._jobstore_engine.dispose)
        self._running = False
        self._active = False
        self._stopping = False

    async def _scheduler_call(self, operation: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        # An accepted database operation must settle before cancellation releases
        # the service's mutation locks or shutdown can report completion.
        return await finish_cleanup(asyncio.to_thread(operation, *args, **kwargs))

    def register_handler(self, target_type: ScheduledTargetType, handler: ScheduleHandler) -> None:
        self._handlers[target_type] = handler

    async def get_schedule_availability(
        self, schedule: ScheduleDefinition,
    ) -> Literal["enabled", "paused", "unavailable"]:
        """Report whether a persisted schedule can run in this runtime."""
        if not schedule.enabled:
            return "paused"
        if not self._running or self._stopping or not self._target_ready(schedule.target_type) or schedule.target_type not in self._handlers:
            return "unavailable"
        job = await self._scheduler_call(self._scheduler.get_job, schedule.job_id or schedule.schedule_id)
        if job is None:
            return "unavailable"
        if not self._active or job.next_run_time is None:
            return "paused"
        return "enabled"

    async def schedule(
        self, definition: ScheduleDefinition, *, expected_revision: float | None = None,
        create_only: bool = False,
    ) -> ScheduleDefinition:
        async with self._data_clear_lock:
            self._assert_schedule_mutation_admitted()
            return await self._schedule_definition(definition, expected_revision=expected_revision, create_only=create_only)

    async def _schedule_definition(
        self,
        definition: ScheduleDefinition,
        *, expected_revision: float | None = None, create_only: bool = False,
    ) -> ScheduleDefinition:
        async with self._schedule_lock:
            existing = await self._repository.get_schedule(definition.schedule_id)
            if create_only:
                fingerprint = await self._repository.get_creation_fingerprint(definition.schedule_id)
                if fingerprint is not None:
                    if (
                        fingerprint != schedule_creation_fingerprint(definition) or existing is None
                        or not existing.same_configuration_as(definition)
                    ):
                        raise ScheduleConflictError("Schedule creation was already accepted; reload the schedule list")
                    if existing.enabled and (await self._scheduler_call(self._scheduler.get_job, existing.job_id or existing.schedule_id)) is None:
                        await self._upsert_job(existing)
                    return existing
            if expected_revision is not None and (existing is None or existing.revision != expected_revision):
                raise ScheduleConflictError("Schedule changed on the center")
            if create_only and existing is not None:
                raise ScheduleConflictError("Schedule identifier is already in use")
            if existing is not None and existing.same_configuration_as(definition):
                job_id = existing.job_id or existing.schedule_id
                if existing.enabled and (await self._scheduler_call(self._scheduler.get_job, job_id)) is None:
                    await self._upsert_job(existing)
                return existing
            if (
                definition.enabled and definition.target_type is ScheduledTargetType.USER_AGENT_TASK
                and not self._target_ready(definition.target_type)
            ):
                raise ScheduleConflictError("Scheduled agent tasks are unavailable")
            self._build_trigger(definition.trigger)
            await self._repository.upsert_schedule(definition, expected_revision=expected_revision, create_only=create_only)
            if existing is not None and (not definition.enabled or existing.trigger != definition.trigger):
                if (key := interval_cadence_hash(existing)) is not None:
                    self._interval_deadlines.pop(key, None)
            if definition.enabled:
                await self._upsert_job(definition, preserve_next_run=existing is not None and existing.trigger == definition.trigger)
            else:
                try:
                    await self._scheduler_call(self._scheduler.remove_job, definition.job_id or definition.schedule_id)
                except JobLookupError:
                    pass
            return await self._readback(definition)

    async def _readback(self, definition: ScheduleDefinition) -> ScheduleDefinition:
        saved = await self._repository.get_schedule(definition.schedule_id)
        if saved is None or not saved.same_configuration_as(definition):
            raise ScheduleReadbackError("The persisted schedule did not match the submitted definition.")
        return saved

    async def schedule_once(
        self,
        *,
        schedule_id: str,
        target_type: ScheduledTargetType,
        target_key: str,
        run_at: float,
        target_payload: dict[str, object],
        metadata: dict[str, object] | None = None,
    ) -> ScheduleDefinition:
        return await self.schedule(
            ScheduleDefinition(
                schedule_id=schedule_id,
                target_type=target_type,
                target_key=target_key,
                trigger=TriggerDefinition(TriggerType.ONCE, {"run_at": run_at}),
                target_payload=dict(target_payload),
                metadata=dict(metadata or {}),
            )
        )

    async def schedule_once_earliest(
        self,
        *,
        schedule_id: str,
        target_type: ScheduledTargetType,
        target_key: str,
        run_at: float,
        target_payload: dict[str, object],
        metadata: dict[str, object] | None = None,
    ) -> ScheduleDefinition:
        """Atomically keep one one-off schedule at its earliest requested time."""
        definition = ScheduleDefinition(
            schedule_id=schedule_id,
            target_type=target_type,
            target_key=target_key,
            trigger=TriggerDefinition(TriggerType.ONCE, {"run_at": run_at}),
            target_payload=dict(target_payload),
            metadata=dict(metadata or {}),
        )
        async with self._data_clear_lock:
            self._assert_schedule_mutation_admitted()
            async with self._schedule_lock:
                return await self._schedule_once_earliest_locked(definition)

    async def _schedule_once_earliest_locked(
        self,
        definition: ScheduleDefinition,
    ) -> ScheduleDefinition:
        """Keep the earliest one-off definition while ``_schedule_lock`` is held."""
        schedule_id = definition.schedule_id
        run_at = float(definition.trigger.config["run_at"])
        existing = await self._repository.get_schedule(schedule_id)
        if existing is not None and existing.trigger.trigger_type is TriggerType.ONCE:
            existing_run_at = await self._repository.get_schedule_next_run_at(existing)
            if (
                existing_run_at is not None
                and existing_run_at > time.time()
                and existing_run_at <= run_at
            ):
                return existing
        if existing is not None:
            await self._unschedule_locked(schedule_id)
        await self._repository.upsert_schedule(definition)
        await self._upsert_job(definition)
        return await self._readback(definition)

    async def schedule_interval(
        self,
        *,
        schedule_id: str,
        target_type: ScheduledTargetType,
        target_key: str,
        seconds: float,
        target_payload: dict[str, object],
        metadata: dict[str, object] | None = None,
    ) -> ScheduleDefinition:
        return await self.schedule(
            ScheduleDefinition(
                schedule_id=schedule_id,
                target_type=target_type,
                target_key=target_key,
                trigger=TriggerDefinition(TriggerType.INTERVAL, {"seconds": seconds}),
                target_payload=dict(target_payload),
                metadata=dict(metadata or {}),
            )
        )

    async def schedule_cron(
        self,
        *,
        schedule_id: str,
        target_type: ScheduledTargetType,
        target_key: str,
        cron: dict[str, object],
        target_payload: dict[str, object],
        metadata: dict[str, object] | None = None,
    ) -> ScheduleDefinition:
        return await self.schedule(
            ScheduleDefinition(
                schedule_id=schedule_id,
                target_type=target_type,
                target_key=target_key,
                trigger=TriggerDefinition(TriggerType.CRON, dict(cron)),
                target_payload=dict(target_payload),
                metadata=dict(metadata or {}),
            )
        )

    async def trigger_now(self, schedule_id: str) -> None:
        await self.execute_schedule(schedule_id, manual=True)

    async def unschedule(
        self,
        schedule_id: str,
        *,
        target_type: ScheduledTargetType | None = None,
        target_key: str | None = None,
        expected_revision: float | None = None,
    ) -> None:
        async with self._schedule_lock:
            await self._unschedule_locked(
                schedule_id,
                target_type=target_type,
                target_key=target_key,
                expected_revision=expected_revision,
            )

    async def _unschedule_locked(
        self,
        schedule_id: str,
        *,
        target_type: ScheduledTargetType | None = None,
        target_key: str | None = None,
        expected_revision: float | None = None,
    ) -> None:
        schedule = await self._repository.get_schedule(schedule_id)
        await self._repository.delete_schedule(schedule_id, expected_revision=expected_revision)
        if await self._repository.get_schedule(schedule_id) is not None:
            raise ScheduleReadbackError("The deleted schedule is still present.")
        if schedule is not None and (key := interval_cadence_hash(schedule)) is not None:
            self._interval_deadlines.pop(key, None)
        job_id = schedule.job_id if schedule is not None else schedule_id
        try:
            await self._scheduler_call(self._scheduler.remove_job, job_id)
        except JobLookupError:
            pass
        if schedule is not None:
            await self._repository.clear_target_schedule_binding(
                schedule.target_type, schedule.target_key
            )
            return
        if target_type is not None and target_key is not None:
            await self._repository.clear_target_schedule_binding(target_type, target_key)

    async def execute_schedule(
        self,
        schedule_id: str,
        *,
        manual: bool = False,
        override_payload: dict[str, Any] | None = None,
        expected_revision: float | None = None,
    ) -> ScheduledExecutionResult:
        """Run a schedule once and block until it completes.

        ``override_payload``, when provided, is merged on top of the stored
        ``schedule.target_payload`` for this execution only — the DB row is
        not mutated, so the next scheduled tick sees the original payload.
        Use this to give a handler one-shot parameters from a manual
        trigger (e.g. ``{"days": 7}`` to backfill instead of the default 1).

        Handlers opt in by reading ``context.schedule.target_payload``;
        handlers that don't read it keep their current behavior.

        For manual triggers from HTTP endpoints (where the request
        shouldn't hang for minutes), prefer ``execute_schedule_async``.
        """
        current_task = asyncio.current_task()
        async with self._data_clear_lock:
            prep = await self._prepare_execution_locked(
                schedule_id,
                manual=manual,
                override_payload=override_payload,
                expected_revision=expected_revision,
            )
            tracks_user_execution = bool(
                prep.early_result is None
                and prep.schedule is not None
                and prep.schedule.target_type is ScheduledTargetType.USER_AGENT_TASK
                and current_task is not None
            )
            if tracks_user_execution:
                assert current_task is not None
                self._active_user_execution_tasks.add(current_task)
            if prep.early_result is None and current_task is not None:
                self._execution_tasks.add(current_task)
        if prep.early_result is not None:
            await self._reschedule_busy_once(prep.schedule)
            return prep.early_result
        try:
            return await self._run_handler_phase(
                schedule=prep.schedule,
                state=prep.state,
                execution_id=prep.execution_id,
                manual=prep.effective_manual,
                started_at=prep.started_at,
                data_generation=prep.data_generation,
            )
        finally:
            if current_task is not None:
                async with self._data_clear_lock:
                    self._active_user_execution_tasks.discard(current_task)
                    self._execution_tasks.discard(current_task)

    async def execute_schedule_async(
        self,
        schedule_id: str,
        *,
        manual: bool = True,
        override_payload: dict[str, Any] | None = None,
    ) -> ScheduledExecutionResult:
        """Fire-and-forget variant of execute_schedule.

        Runs the synchronous setup (lookup, lock, execution record) inline
        so the caller learns about ``schedule_not_found`` / ``target_busy``
        immediately, then spawns the handler in a background task and
        returns ``{success=True, message='queued'}`` with the execution_id.

        Used by the manual-trigger HTTP endpoint to avoid the request
        hanging for the entire handler duration (e.g. multi-day diary
        backfills that take several minutes).
        """

        async def _runner() -> None:
            try:
                await self._run_handler_phase(
                    schedule=prep.schedule,
                    state=prep.state,
                    execution_id=prep.execution_id,
                    manual=prep.effective_manual,
                    started_at=prep.started_at,
                    data_generation=prep.data_generation,
                )
            except Exception as exc:  # pragma: no cover — already recorded
                # _run_handler_phase records failure to the execution row
                # before re-raising; the re-raise is for the original sync
                # caller. In the async path the exception is logged and
                # swallowed so the asyncio loop doesn't print "Task exception
                # was never retrieved" tracebacks.
                logger.warning(
                    "background schedule execution raised",
                    schedule_id=schedule_id,
                    error=str(exc),
                )
            finally:
                current_task = asyncio.current_task()
                if current_task is not None:
                    async with self._data_clear_lock:
                        self._active_user_execution_tasks.discard(current_task)

        async with self._data_clear_lock:
            prep = await self._prepare_execution_locked(
                schedule_id,
                manual=manual,
                override_payload=override_payload,
            )
            if prep.early_result is not None:
                early_result = prep.early_result
            else:
                early_result = None
                task = asyncio.create_task(
                    _runner(),
                    name=f"schedule-run-{schedule_id}-{prep.execution_id}",
                )
                if (
                    prep.schedule is not None
                    and prep.schedule.target_type is ScheduledTargetType.USER_AGENT_TASK
                ):
                    self._active_user_execution_tasks.add(task)
                self._execution_tasks.add(task)
                task.add_done_callback(self._execution_tasks.discard)
        if early_result is not None:
            await self._reschedule_busy_once(prep.schedule)
            return early_result

        return ScheduledExecutionResult(
            success=True,
            message="queued",
            stats={
                "execution_id": prep.execution_id,
                "status": "running",
            },
        )

    async def _reschedule_busy_once(
        self,
        busy: ScheduleDefinition | None,
    ) -> None:
        """Reschedule only the unchanged firing that failed to acquire the target."""
        if busy is None or busy.trigger.trigger_type is not TriggerType.ONCE:
            return
        async with self._data_clear_lock:
            async with self._schedule_lock:
                schedule = await self._repository.get_schedule(busy.schedule_id)
                if schedule is None or not schedule.enabled or schedule.revision != busy.revision:
                    return
                self._assert_schedule_mutation_admitted()

                retry_count = int(schedule.metadata.get(_BUSY_ONCE_RETRY_METADATA_KEY, 0)) + 1
                delay_seconds = min(
                    _BUSY_ONCE_MAX_RETRY_DELAY_SECONDS,
                    2.0 ** min(max(0, retry_count - 1), 5),
                )
                replacement = dataclasses.replace(
                    schedule,
                    trigger=TriggerDefinition(
                        TriggerType.ONCE,
                        {"run_at": time.time() + delay_seconds},
                    ),
                    metadata={
                        **schedule.metadata,
                        _BUSY_ONCE_RETRY_METADATA_KEY: retry_count,
                    },
                )
                await self._schedule_once_earliest_locked(replacement)

    async def _prepare_execution_locked(
        self,
        schedule_id: str,
        *,
        manual: bool,
        override_payload: dict[str, Any] | None,
        expected_revision: float | None = None,
    ) -> "_ExecutionPrep":
        """Prepare an execution while the data-clear admission lock is held."""
        if not self._running or self._stopping:
            return self._early_execution_prep("scheduler_not_running")
        schedule, early_result = await self._load_execution_schedule(
            schedule_id,
            override_payload=override_payload,
        )
        if early_result is not None:
            return early_result
        assert schedule is not None
        if expected_revision is not None and schedule.revision != expected_revision:
            raise ScheduleConflictError("Schedule changed on the center")
        if self._data_clear_active:
            return self._early_execution_prep("data_clear_in_progress")
        if not self._target_ready(schedule.target_type):
            return self._early_execution_prep("capability_unavailable")

        effective_manual = manual or bool(schedule.metadata.get("manual", False))
        started_at = time.time()
        if schedule.target_type is ScheduledTargetType.SOURCE_SYNC:
            return await self._prepare_source_sync_execution(
                schedule=schedule,
                effective_manual=effective_manual,
                started_at=started_at,
            )

        try:
            admission = await self._repository.begin_handler_execution(
                schedule, manual=effective_manual, started_at=started_at,
            )
        except ScheduleConflictError:
            return self._early_execution_prep("schedule_changed")
        if admission is None:
            return _ExecutionPrep(schedule=schedule, early_result=ScheduledExecutionResult(False, "target_busy"))
        execution_id, state = admission
        return _ExecutionPrep(
            schedule=schedule,
            state=state,
            execution_id=execution_id,
            effective_manual=effective_manual,
            started_at=started_at,
            data_generation=self._data_generation,
        )

    async def _load_execution_schedule(
        self,
        schedule_id: str,
        *,
        override_payload: dict[str, Any] | None,
    ) -> tuple[ScheduleDefinition | None, _ExecutionPrep | None]:
        schedule = await self._repository.get_schedule(schedule_id)
        if schedule is None:
            return None, self._early_execution_prep("schedule_not_found")
        if schedule.target_type is ScheduledTargetType.USER_AGENT_TASK:
            if not schedule.enabled:
                return None, self._early_execution_prep("schedule_disabled")
            if override_payload:
                return None, self._early_execution_prep("agent_task_override_forbidden")
        if override_payload:
            schedule = dataclasses.replace(
                schedule,
                target_payload={**schedule.target_payload, **override_payload},
            )
        return schedule, None

    async def _prepare_source_sync_execution(
        self,
        *,
        schedule: ScheduleDefinition,
        effective_manual: bool,
        started_at: float,
    ) -> _ExecutionPrep:
        # SOURCE_SYNC has its own enqueue-and-return path so the sync caller
        # still gets the "source_sync_enqueued" reply.
        admitted = await self._repository.enqueue_source_sync_execution(
            schedule=schedule,
            manual=effective_manual,
            started_at=started_at,
        )
        if admitted is None:
            return _ExecutionPrep(schedule=schedule, early_result=ScheduledExecutionResult(False, "target_busy"))
        if schedule.trigger.trigger_type == TriggerType.ONCE:
            await self._repository.delete_schedule(schedule.schedule_id)
        return self._early_execution_prep(
            "source_sync_enqueued",
            success=True,
            stats={
                "job_id": admitted.job_id,
                "execution_id": admitted.execution_id,
            },
        )

    @staticmethod
    def _early_execution_prep(
        message: str,
        *,
        success: bool = False,
        stats: dict[str, Any] | None = None,
    ) -> _ExecutionPrep:
        return _ExecutionPrep(
            early_result=ScheduledExecutionResult(
                success=success,
                message=message,
                stats=stats or {},
            )
        )

    async def _run_handler_phase(
        self,
        *,
        schedule,
        state,
        execution_id: str,
        manual: bool,
        started_at: float,
        data_generation: int,
    ) -> ScheduledExecutionResult:
        """Call the handler and record success/failure on the execution row.

        Re-raises the original exception so callers running synchronously
        can propagate it (e.g. ``trigger_now`` test asserts on the raise).
        """
        handler = self._handlers.get(schedule.target_type)
        try:
            if handler is None:
                raise RuntimeError(f"Unhandled schedule target: {schedule.target_type.value}")
            context = ScheduledExecutionContext(
                schedule=schedule, target_state=state, runtime_dir=self._runtime_dir,
                triggered_at=started_at, manual=manual, data_generation=data_generation,
            )
            deferred = False
            try:
                priority = LLMRequestPriority.MEDIUM if manual else LLMRequestPriority.LOW
                with model_priority_scope(priority):
                    result = await handler(context)
            except ScheduleTargetUnavailableError:
                deferred = True
                result = ScheduledExecutionResult(False, "capability_unavailable")
            async with self._data_clear_lock:
                await self._assert_execution_settlement_current(
                    schedule,
                    data_generation,
                )
                await self._repository.complete_execution_result(
                    execution_id,
                    schedule=schedule,
                    result=result,
                    scheduler_job_id=schedule.job_id or schedule.schedule_id,
                    finished_at=time.time(),
                )
            if schedule.trigger.trigger_type == TriggerType.ONCE:
                await self._settle_once_schedule(schedule, deferred=deferred)
            return result
        except (Exception, asyncio.CancelledError) as exc:
            error = "execution_cancelled" if isinstance(exc, asyncio.CancelledError) else str(exc)
            async with self._data_clear_lock:
                await self._assert_execution_settlement_current(
                    schedule,
                    data_generation,
                )
                await self._repository.complete_execution_failure(
                    execution_id,
                    schedule=schedule,
                    error=error,
                    scheduler_job_id=schedule.job_id or schedule.schedule_id,
                    finished_at=time.time(),
                )
            if schedule.trigger.trigger_type == TriggerType.ONCE and not isinstance(exc, asyncio.CancelledError):
                await self._settle_once_schedule(schedule, deferred=False)
            raise

    @asynccontextmanager
    async def user_data_clear_boundary(self) -> AsyncIterator[None]:
        """Seal scheduler execution and retire stale user-task handlers."""

        current_task = asyncio.current_task()
        async with self._data_clear_lock:
            if self._data_clear_active:
                raise RuntimeError("Scheduler data clear is already in progress")
            self._data_clear_active = True
            self._data_generation += 1
            stale_tasks = [
                task
                for task in self._active_user_execution_tasks
                if task is not current_task and not task.done()
            ]
        try:
            for task in stale_tasks:
                task.cancel()
            if stale_tasks:
                await asyncio.gather(*stale_tasks, return_exceptions=True)
            yield
        finally:
            async with self._data_clear_lock:
                self._data_clear_active = False

    async def clear_user_data(self) -> dict[str, int]:
        """Delete scheduler-owned user content inside the clear boundary."""

        async with self._data_clear_lock:
            if not self._data_clear_active:
                raise RuntimeError("Scheduler user data clear requires an active clear boundary")
        async with self._schedule_lock:
            user_schedules = [
                schedule
                for schedule in await self._repository.list_schedules(enabled_only=False)
                if schedule.target_type is ScheduledTargetType.USER_AGENT_TASK
            ]
            for schedule in user_schedules:
                try:
                    await self._scheduler_call(self._scheduler.remove_job, schedule.job_id or schedule.schedule_id)
                except Exception:
                    pass
            self._interval_deadlines.clear()
            self._persisted_interval_deadlines.clear()
            return await self._repository.clear_user_data()

    async def run_user_agent_effect(
        self,
        context: ScheduledExecutionContext,
        operation: Callable[[], Awaitable[_T]],
    ) -> _T:
        """Serialize dispatch with changes to the admitted schedule and data generation."""

        async with self._data_clear_lock:
            self._assert_execution_generation(context.data_generation)
            admitted = context.schedule
            current = await self._repository.get_schedule(admitted.schedule_id)
            if (
                current is None or not current.enabled
                or current.target_type is not ScheduledTargetType.USER_AGENT_TASK
                or current.revision != admitted.revision or not current.same_configuration_as(admitted)
            ):
                raise ScheduleConflictError("Schedule changed before dispatch")
            if not self._target_ready(current.target_type):
                raise ScheduleTargetUnavailableError("Agent schedule lost readiness")
            return await operation()

    def _assert_schedule_mutation_admitted(self) -> None:
        if self._data_clear_active:
            raise SchedulerDataClearInProgressError("Scheduler data clear is in progress")

    def _assert_execution_generation(self, data_generation: int) -> None:
        if self._data_clear_active or data_generation != self._data_generation:
            raise SchedulerDataClearInProgressError(
                "Scheduled execution crossed a user data clear boundary"
            )

    async def _assert_execution_settlement_current(
        self,
        schedule: ScheduleDefinition,
        data_generation: int,
    ) -> None:
        try:
            self._assert_execution_generation(data_generation)
        except SchedulerDataClearInProgressError:
            await self._repository.release_target_after_data_clear(
                schedule.target_type,
                schedule.target_key,
            )
            raise

    async def _settle_once_schedule(self, executed: ScheduleDefinition, *, deferred: bool) -> None:
        """Only the admitted revision can be consumed or re-armed."""
        async with self._schedule_lock:
            if deferred:
                current = await self._repository.get_schedule(executed.schedule_id)
                if current and current.enabled and current.revision == executed.revision:
                    await self._upsert_job(current)
                return
            try:
                await self._unschedule_locked(executed.schedule_id, expected_revision=executed.revision)
            except ScheduleConflictError:
                # The attempt owns no subsequent revision or job binding.
                return

    async def get_schedule(self, schedule_id: str) -> ScheduleDefinition | None:
        """Read a schedule definition without exposing the scheduler repository."""
        return await self._repository.get_schedule(schedule_id)

    async def get_target_state(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
    ):
        return await self._repository.get_target_state(target_type, target_key)

    async def update_target_cursor(
        self,
        target_type: ScheduledTargetType,
        target_key: str,
        *,
        cursor: str,
        watermark_ts: float | None = None,
    ) -> None:
        """Persist a partial cursor checkpoint during batch ingestion."""
        await self._repository.update_target_cursor(
            target_type,
            target_key,
            cursor=cursor,
            watermark_ts=watermark_ts,
        )

    async def refresh_availability(self, *, contributors_ready: bool = False) -> None:
        """Reconcile paused jobs after capability startup or reconfiguration."""
        async with self._schedule_lock:
            schedules = await self._repository.list_schedules(enabled_only=True)
            for schedule in schedules:
                job = await self._scheduler_call(self._scheduler.get_job, schedule.job_id or schedule.schedule_id)
                ready = self._target_ready(schedule.target_type)
                if not ready and job is not None and job.next_run_time is not None:
                    await self._upsert_job(schedule)
                elif ready and (job is None or job.next_run_time is None):
                    await self._upsert_job(schedule)

            if contributors_ready:
                registered = {interval_cadence_hash(schedule) for schedule in schedules}
                for key in self._interval_deadlines.keys() - registered:
                    del self._interval_deadlines[key]
            if self._persisted_interval_deadlines != self._interval_deadlines:
                await self._repository.save_interval_deadlines(self._interval_deadlines)
                self._persisted_interval_deadlines = dict(self._interval_deadlines)

    async def _restore_persisted_jobs(self) -> None:
        async with self._schedule_lock:
            for schedule in await self._repository.list_schedules(enabled_only=True):
                await self._upsert_job(schedule)

    async def _upsert_job(self, schedule: ScheduleDefinition, *, preserve_next_run: bool = True) -> None:
        trigger = self._build_trigger(schedule.trigger)
        job_id = schedule.job_id or schedule.schedule_id
        target_ready = self._target_ready(schedule.target_type)
        await self._scheduler_call(
            self._replace_job, schedule, trigger, job_id, target_ready, preserve_next_run,
        )
        await self._repository.update_schedule_binding(schedule.schedule_id, job_id=job_id)

    def _replace_job(
        self, schedule: ScheduleDefinition, trigger: Any, job_id: str,
        target_ready: bool, preserve_next_run: bool,
    ) -> None:
        # Keep the existing cadence when contributors register again. Replacing
        # under the job store's lock prevents a concurrent tick from advancing
        # the deadline between our read and write.
        with self._scheduler._jobstores_lock:
            add_kwargs: dict[str, object] = {}
            existing = self._scheduler.get_job(job_id)
            key = interval_cadence_hash(schedule)
            remembered = self._interval_deadlines.get(key) if key else None
            if preserve_next_run and existing is not None and existing.next_run_time is not None:
                add_kwargs["next_run_time"] = existing.next_run_time
                if key and not target_ready:
                    self._interval_deadlines[key] = existing.next_run_time.timestamp()
            elif remembered is not None:
                add_kwargs["next_run_time"] = self._coerce_datetime(remembered)
            if not target_ready:
                add_kwargs["next_run_time"] = None
            self._scheduler.add_job(
                dispatch_scheduled_job,
                trigger=trigger,
                id=job_id,
                args=[schedule.schedule_id],
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=schedule.misfire_grace_seconds(self._agent_timeout),
                **add_kwargs,
            )
            if key and target_ready:
                self._interval_deadlines.pop(key, None)

    def _build_trigger(self, trigger: TriggerDefinition):
        if trigger.trigger_type == TriggerType.ONCE:
            return DateTrigger(run_date=self._coerce_datetime(trigger.config.get("run_at")))
        if trigger.trigger_type == TriggerType.INTERVAL:
            return IntervalTrigger(seconds=float(trigger.config.get("seconds", 60.0)))
        if trigger.trigger_type == TriggerType.CRON:
            return CronTrigger(**trigger.config)
        raise ValueError(f"Unsupported trigger type: {trigger.trigger_type}")

    @staticmethod
    def _coerce_datetime(value: object):
        from datetime import datetime, timezone

        if isinstance(value, datetime):
            return value
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
