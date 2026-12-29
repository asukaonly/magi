"""Schedule background attempts under one concurrency cap.

Startup settles interrupted attempts and lost grants, then reconciles trigger
owners before dispatching any pending rows. Shutdown stops admission and
joins all live attempts, including their terminal notifications.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from copy import deepcopy
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Awaitable, Callable

import structlog

from magi.control.cancel import CancellationProbe
from magi.core.async_cleanup import finish_cleanup
from magi.config.models import BackgroundTasksSettings
from ..child_owner import ChildOwner
from ..execution.task_budget import worker_launch_reservation
from .admission import ConversationScope
from .attempt import ActiveAttempt
from .authorization import DispatchAuthority, LiveGrant
from .contracts import (
    BackgroundTask,
    BackgroundTaskEvent,
    BackgroundTaskSpec,
    BackgroundTaskStatus,
)
from .executor import BackgroundTaskExecutor, BackgroundTaskRunFn
from .store import BackgroundTaskStore

__all__ = [
    "BackgroundTaskAdmissionBlockedError",
    "BackgroundTaskAttemptListener",
    "BackgroundTaskListener",
    "BackgroundTaskManager",
    "TERMINAL_BACKGROUND_TASK_STATUSES",
]

#: Statuses that represent a run-to-completion outcome worth notifying
#: external observers about (completion handshake, UI refresh, etc.).
TERMINAL_BACKGROUND_TASK_STATUSES = BackgroundTaskStatus.terminal()

#: Callback invoked after a background task reaches a terminal status.
#: Implementations must be coroutine functions; raised exceptions are
#: caught and logged so one faulty listener cannot block the others.
BackgroundTaskListener = Callable[[BackgroundTask], Awaitable[None]]
BackgroundTaskAttemptListener = Callable[[BackgroundTask], Awaitable[None]]


logger = structlog.get_logger(__name__)
_PARENT_REVOKED = "parent_revoked"
_CANCELLATION_DRAIN_SECONDS = 30.0


class BackgroundTaskAdmissionBlockedError(RuntimeError):
    """Raised when runtime or conversation policy prevents task admission."""


class BackgroundTaskManager:
    """Schedules :class:`BackgroundTask` runs under a concurrency cap."""

    def __init__(
        self,
        *,
        store: BackgroundTaskStore,
        run_fn: BackgroundTaskRunFn,
        settings: BackgroundTasksSettings | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._settings = (settings or BackgroundTasksSettings()).model_copy()
        self._store = store
        self._run_fn = run_fn
        self._authority = DispatchAuthority()
        self._dispatch_checks: dict[str, LiveGrant] = {}
        self._clock = clock
        self._executor: BackgroundTaskExecutor | None = None
        self._queue: asyncio.Queue[str] | None = None
        self._semaphore: asyncio.BoundedSemaphore | None = None
        self._dispatcher_task: asyncio.Task[None] | None = None
        self._running: dict[str, ActiveAttempt] = {}
        self._terminal_notifications: dict[
            tuple[str, int],
            asyncio.Task[None],
        ] = {}
        self._attempt_notifications: dict[
            tuple[str, int],
            asyncio.Task[None],
        ] = {}
        self._listeners: list[BackgroundTaskListener] = []
        self._attempt_listeners: list[BackgroundTaskAttemptListener] = []
        self._started = False
        self._stopping = False
        self._lock = asyncio.Lock()
        self._admission_lock = asyncio.Lock()
        self._admission_scopes: dict[object, ConversationScope] = {}

    # ------------------------------------------------------------------
    # Accessors
    # ------------------------------------------------------------------

    @property
    def store(self) -> BackgroundTaskStore:
        """Expose the underlying persistence store for read-only queries."""
        return self._store

    @property
    def max_concurrent(self) -> int:
        """Hard cap on simultaneously running background tasks (read-only)."""
        return self._settings.max_concurrent

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        """The background execution policy of this runtime generation."""
        return self._settings.enabled

    @property
    def accepting_work(self) -> bool:
        return self.enabled and self._started and not self._stopping

    def _require_accepting_work(self) -> None:
        self._require_started()
        if not self.accepting_work:
            raise BackgroundTaskAdmissionBlockedError("Background task execution is disabled or stopping")

    def register_trigger_guard(
        self, trigger_type: str, guard: Callable[[BackgroundTask], Awaitable[None]],
    ) -> None:
        """Give the durable trigger owner control of admission and retries."""
        self._authority.register(trigger_type, guard)

    async def start(
        self, *, reconcile: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Idempotent: safe to call multiple times. Second call is a noop."""
        if self._started:
            return
        await self._store.initialize()
        self._executor = BackgroundTaskExecutor(
            store=self._store,
            run_fn=self._run_fn,
            default_timeout_seconds=self._settings.default_task_timeout_seconds,
            on_attempt_started=self._schedule_attempt_notification,
            clock=self._clock or time.time,
        )
        self._queue = asyncio.Queue()
        self._semaphore = asyncio.BoundedSemaphore(self._settings.max_concurrent)

        recovered = await self._store.recover_interrupted_tasks(cancel_pending=not self.enabled)
        if recovered:
            logger.info(
                "background tasks recovered from restart",
                count=len(recovered),
                task_ids=[t.task_id for t in recovered],
            )
            for task in recovered:
                await self._notify_listeners(task)

        pending = await self._store.list_pending_ids()
        for task_id in pending:
            self._queue.put_nowait(task_id)

        self._started = True
        try:
            # Rehydrated work and new claims stay queued until every owner has reconciled.
            if reconcile is not None:
                await reconcile()
        except BaseException:
            await self.stop()
            raise
        if self.enabled:
            self._dispatcher_task = asyncio.create_task(
                self._dispatch_loop(), name="background-task-dispatcher"
            )
        logger.info(
            "background task manager started",
            max_concurrent=self._settings.max_concurrent,
            enabled=self.enabled,
            pending_rehydrated=len(pending),
            settled_on_restart=len(recovered),
        )

    async def stop(self) -> None:
        """Cancel the dispatcher and any in-flight attempts."""
        if not self._started or self._stopping:
            return
        self._stopping = True
        # Drain a durable admission and its handle publication before teardown.
        async with self._admission_lock:
            if self._dispatcher_task is not None:
                self._dispatcher_task.cancel()

        if self._dispatcher_task is not None:
            try:
                await self._dispatcher_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._dispatcher_task = None

        # Snapshot to avoid mutating during iteration when tasks finish.
        in_flight = list(self._running.items())
        for _, attempt in in_flight:
            attempt.cancel("shutdown")
            attempt.runner.cancel()
        for task_id, attempt in in_flight:
            try:
                await attempt.runner
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                logger.debug(
                    "background task attempt did not exit cleanly on stop",
                    bg_task_id=task_id,
                )

        notifications = list(self._terminal_notifications.values())
        if notifications:
            await asyncio.gather(*notifications, return_exceptions=True)
        self._terminal_notifications.clear()
        attempt_notifications = list(self._attempt_notifications.values())
        if attempt_notifications:
            await asyncio.gather(*attempt_notifications, return_exceptions=True)
        self._attempt_notifications.clear()
        for _, entry in in_flight:
            entry.close()
        self._running.clear()
        self._dispatch_checks.clear()
        self._started = False
        self._stopping = False
        logger.info("background task manager stopped")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def enqueue(
        self,
        spec: BackgroundTaskSpec,
        *,
        task_id: str | None = None,
        cancel_token: CancellationProbe | None = None,
        on_admitted: Callable[[str], Awaitable[None]] | None = None,
    ) -> BackgroundTask:
        """Publish a durable handle before allowing the dispatcher to run."""
        task = BackgroundTask.new(spec, task_id=task_id)
        await self._admit_tasks([task], cancel_token=cancel_token, on_admitted=on_admitted)
        return task

    async def enqueue_group(
        self, specs: list[BackgroundTaskSpec], *, parallel: bool, cancel_token: CancellationProbe | None,
    ) -> list[BackgroundTask]:
        """Validate the entire group before any member becomes visible to the dispatcher."""
        if not specs:
            raise ValueError("An empty background group cannot be launched")
        ids = tuple(BackgroundTask.allocate_id() for _ in specs)
        tasks = [
            BackgroundTask.new(replace(spec, serial_task_ids=() if parallel else ids), task_id=task_id)
            for spec, task_id in zip(specs, ids, strict=True)
        ]
        async with worker_launch_reservation(len(tasks)) as begin_commit:
            await self._admit_tasks(tasks, cancel_token=cancel_token, on_committing=begin_commit)
        return tasks

    async def _admit_tasks(
        self, tasks: list[BackgroundTask], *, cancel_token: CancellationProbe | None,
        on_admitted: Callable[[str], Awaitable[None]] | None = None,
        on_committing: Callable[[], None] | None = None,
    ) -> None:
        async with self._admission_lock:
            self._require_accepting_work()
            grants: dict[str, LiveGrant] = {}
            for task in tasks:
                self._assert_admitted(task_id=task.task_id, spec=task.spec)
                if task.spec.agent_run_checkpoint is not None and await self._store.get_task(task.task_id) is not None:
                    raise ValueError("Chat continuation already admitted")
                grant = await self._authority.admit(task)
                if grant is not None:
                    grants[task.task_id] = grant
            if cancel_token and await cancel_token.is_cancelled():
                raise asyncio.CancelledError
            self._require_accepting_work()
            assert self._queue is not None
            queue = self._queue

            async def commit() -> None:
                await self._store.create_pending_group(
                    tasks, cancel_token=cancel_token, on_committing=on_committing,
                )
                if on_admitted is not None:
                    try:
                        await on_admitted(tasks[0].task_id)
                    except BaseException:
                        await self.cancel(tasks[0].task_id, reason="admission_publication_failed")
                        raise
                self._dispatch_checks.update(grants)
                for task in tasks:
                    if not task.spec.serial_task_ids or task.spec.serial_task_ids[0] == task.task_id:
                        queue.put_nowait(task.task_id)
                logger.info("Background tasks admitted", count=len(tasks), serial=bool(tasks[0].spec.serial_task_ids))

            await finish_cleanup(commit())

    @asynccontextmanager
    async def conversation_scope_boundary(
        self,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        origin_turn_ids: set[str] | None = None,
        task_ids: set[str] | None = None,
        pending_message_ids: set[str] | None = None,
        reason: str = "conversation_deleted",
        timeout_seconds: float = _CANCELLATION_DRAIN_SECONDS,
    ) -> AsyncIterator[None]:
        """Seal one scope against enqueue, then drain all existing work."""

        self._require_started()
        scope = ConversationScope.from_selectors(
            user_id=user_id,
            session_id=session_id,
            origin_turn_ids=origin_turn_ids,
            task_ids=task_ids,
            pending_message_ids=pending_message_ids,
        )
        token = object()
        async with self._admission_lock:
            self._admission_scopes[token] = scope
        try:
            await self.cancel_scope_and_wait(
                user_id=user_id,
                session_id=session_id,
                origin_turn_ids=(
                    set(scope.origin_turn_ids) if scope.origin_turn_ids is not None else None
                ),
                task_ids=(set(scope.task_ids) if scope.task_ids is not None else None),
                pending_message_ids=(
                    set(scope.pending_message_ids)
                    if scope.pending_message_ids is not None
                    else None
                ),
                reason=reason,
                timeout_seconds=timeout_seconds,
            )
            yield
            await self._store.discard_tool_effects_for_scope(
                user_id=user_id,
                session_id=session_id,
                turn_ids=(
                    set(scope.origin_turn_ids) if scope.origin_turn_ids is not None else None
                ),
                task_ids=(set(scope.task_ids) if scope.task_ids is not None else None),
            )
        finally:
            async with self._admission_lock:
                self._admission_scopes.pop(token, None)

    async def clear_all_history(self) -> dict[str, int]:
        """Delete every durable task record while global admission is sealed."""

        self._require_started()
        async with self._admission_lock:
            if not any(scope.is_global for scope in self._admission_scopes.values()):
                raise RuntimeError("Background task history clear requires a global admission seal")
            return await self._store.clear_all()

    async def cancel(self, task_id: str, *, reason: str = "user_requested") -> bool:
        """Request cancellation of a running or pending task.

        Returns ``True`` when a cancellation was actually triggered,
        ``False`` if the task is unknown or already terminal.
        """
        self._require_started()
        async with self._lock:
            task = await self._store.persist_cancellation_request(
                task_id=task_id, reason=reason,
                updated_at=self._clock() if self._clock is not None else time.time(),
            )
            if task is None:
                return False
            self._signal_cancellation(task, reason)
            return True

    def _signal_cancellation(self, task: BackgroundTask, reason: str) -> None:
        entry = self._running.get(task.task_id)
        if entry is not None:
            entry.cancel(reason)
        if task.status is BackgroundTaskStatus.CANCELLED:
            self._dispatch_checks.pop(task.task_id, None)
            # A registered attempt owns its terminal notification even before startup.
            if entry is None:
                self._schedule_terminal_notification(task)

    async def revoke_children(self, owner: ChildOwner) -> list[str]:
        """Serialize parent withdrawal with admission and drain only its live children."""
        self._require_started()
        reason = _PARENT_REVOKED
        async with self._admission_lock, self._lock:
            tasks = await self._store.cancel_children(
                owner, reason=reason, updated_at=self._clock() if self._clock is not None else time.time(),
            )
            runners = []
            for task in tasks:
                self._signal_cancellation(task, reason)
                entry = self._running.get(task.task_id)
                if entry is not None:
                    runners.append(entry.runner)
        if runners:
            _, pending = await asyncio.wait(runners, timeout=_CANCELLATION_DRAIN_SECONDS)
            if pending:
                raise RuntimeError("Background child cancellation did not settle")
        return [task.task_id for task in tasks]

    async def get_task(self, task_id: str) -> BackgroundTask | None:
        """Read one durable task for child status and await projections."""

        self._require_started()
        return await self._store.get_task(task_id)

    async def await_terminal(
        self,
        task_id: str,
        *,
        timeout_seconds: float,
        return_on_input: bool = False,
    ) -> BackgroundTask | None:
        """Wait until the task finishes or the caller must supply user input."""

        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, timeout_seconds)
        while True:
            task = await self.get_task(task_id)
            if task is None or task.status.is_terminal or (
                return_on_input and task.status is BackgroundTaskStatus.SUSPENDED_WAITING_USER
            ):
                return task
            remaining = deadline - loop.time()
            if remaining <= 0:
                return task
            await asyncio.sleep(min(0.1, remaining))

    async def cancel_scope_and_wait(
        self,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        origin_turn_ids: set[str] | None = None,
        task_ids: set[str] | None = None,
        pending_message_ids: set[str] | None = None,
        reason: str = "conversation_deleted",
        timeout_seconds: float = _CANCELLATION_DRAIN_SECONDS,
    ) -> int:
        """Cancel matching work and wait through terminal listeners."""

        self._require_started()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.1, float(timeout_seconds))
        normalized_turn_ids = (
            {
                turn_id
                for raw_turn_id in origin_turn_ids
                if (turn_id := str(raw_turn_id or "").strip())
            }
            if origin_turn_ids is not None
            else None
        )
        normalized_task_ids = (
            {task_id for raw_task_id in task_ids if (task_id := str(raw_task_id or "").strip())}
            if task_ids is not None
            else None
        )
        normalized_pending_message_ids = (
            {
                message_id
                for raw_message_id in pending_message_ids
                if (message_id := str(raw_message_id or "").strip())
            }
            if pending_message_ids is not None
            else None
        )

        def matches(task: BackgroundTask) -> bool:
            if user_id is not None and task.spec.user_id != user_id:
                return False
            if session_id is not None and task.spec.session_id != session_id:
                return False
            identifiers = (
                normalized_turn_ids,
                normalized_task_ids,
                normalized_pending_message_ids,
            )
            if all(values is None for values in identifiers):
                return True
            return bool(
                (
                    normalized_turn_ids is not None
                    and task.spec.origin_turn_id in normalized_turn_ids
                )
                or (normalized_task_ids is not None and task.task_id in normalized_task_ids)
                or (
                    normalized_pending_message_ids is not None
                    and str(task.spec.pending_message_id or "").strip()
                    in normalized_pending_message_ids
                )
            )

        # Seal already-terminal pending completions before cancellation can
        # yield to a startup drain or another producer claim.
        await self._store.discard_pending_completions_in_scope(
            user_id=user_id,
            session_id=session_id,
            origin_turn_ids=normalized_turn_ids,
            task_ids=normalized_task_ids,
            pending_message_ids=normalized_pending_message_ids,
        )

        nonterminal = await self._store.list_tasks(
            user_id=user_id,
            session_id=session_id,
            statuses=[
                BackgroundTaskStatus.PENDING,
                BackgroundTaskStatus.RUNNING,
                BackgroundTaskStatus.CANCELLING,
                BackgroundTaskStatus.SUSPENDED_WAITING_USER,
            ],
            limit=10_000,
        )
        target_ids = {task.task_id for task in nonterminal if matches(task)}
        running_snapshot = list(self._running.items())
        for task_id, _entry in running_snapshot:
            task = await self._store.get_task(task_id)
            if task is not None and matches(task):
                target_ids.add(task_id)
        for task_id, _attempt_index in list(self._terminal_notifications):
            task = await self._store.get_task(task_id)
            if task is not None and matches(task):
                target_ids.add(task_id)
        for task_id, _attempt_index in list(self._attempt_notifications):
            task = await self._store.get_task(task_id)
            if task is not None and matches(task):
                target_ids.add(task_id)

        for task_id in sorted(target_ids):
            await self.cancel(task_id, reason=reason)

        attempts = [
            entry.runner
            for task_id, entry in list(self._running.items())
            if task_id in target_ids
        ]
        notifications = [
            notification
            for (task_id, _attempt_index), notification in list(
                self._terminal_notifications.items()
            )
            if task_id in target_ids
        ]
        attempt_notifications = [
            notification
            for (task_id, _attempt_index), notification in list(self._attempt_notifications.items())
            if task_id in target_ids
        ]
        current = asyncio.current_task()
        if any(
            task is current
            for task in [
                *attempts,
                *notifications,
                *attempt_notifications,
            ]
        ):
            raise RuntimeError("Background task cannot delete its own conversation scope")
        waiters = [*attempts, *notifications, *attempt_notifications]
        if waiters:
            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        *(asyncio.shield(waiter) for waiter in waiters),
                    ),
                    timeout=max(0.001, deadline - loop.time()),
                )
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    "Background conversation work did not stop before deletion"
                ) from exc

        while True:
            late_notifications = [
                notification
                for (task_id, _attempt_index), notification in [
                    *list(self._attempt_notifications.items()),
                    *list(self._terminal_notifications.items()),
                ]
                if task_id in target_ids and not notification.done()
            ]
            if not late_notifications:
                break
            if any(notification is current for notification in late_notifications):
                raise RuntimeError("Background task cannot delete its own conversation scope")
            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        *(asyncio.shield(notification) for notification in late_notifications),
                    ),
                    timeout=max(0.001, deadline - loop.time()),
                )
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    "Background conversation work did not stop before deletion"
                ) from exc

        remaining = await self._store.list_tasks(
            user_id=user_id,
            session_id=session_id,
            statuses=[
                BackgroundTaskStatus.PENDING,
                BackgroundTaskStatus.RUNNING,
                BackgroundTaskStatus.CANCELLING,
                BackgroundTaskStatus.SUSPENDED_WAITING_USER,
            ],
            limit=10_000,
        )
        if any(matches(task) for task in remaining):
            raise RuntimeError("Background conversation work remained active before deletion")

        while True:
            _discarded, processing = await self._store.discard_pending_completions_in_scope(
                user_id=user_id,
                session_id=session_id,
                origin_turn_ids=normalized_turn_ids,
                task_ids=normalized_task_ids,
                pending_message_ids=normalized_pending_message_ids,
            )
            if processing == 0:
                break
            remaining_seconds = deadline - loop.time()
            if remaining_seconds <= 0:
                raise RuntimeError("Background completion delivery did not stop before deletion")
            await asyncio.sleep(min(0.01, remaining_seconds))
        return len(target_ids)

    async def suspend_waiting_user(
        self, task_id: str, *, request_id: str, reason: str = "awaiting_user_answer",
    ) -> bool:
        """Park one live attempt for a specific user question."""
        self._require_started()
        entry = self._running.get(task_id)
        if entry is None or not self.accepting_work:
            return False
        return await finish_cleanup(entry.suspend(request_id, reason))

    async def resume_from_wait(self, task_id: str, *, request_id: str) -> bool:
        """A stale question or attempt can never reopen a run."""
        self._require_started()
        entry = self._running.get(task_id)
        if entry is None or not self.accepting_work:
            return False
        return await entry.resume(request_id)

    def can_retry(self, task: BackgroundTask) -> bool:
        """Only the owner can reauthorize a protected run or reconcile an uncertain effect."""
        return (
            self.accepting_work
            and task.status in {BackgroundTaskStatus.FAILED, BackgroundTaskStatus.CANCELLED}
            and task.spec.agent_run_checkpoint is None and task.cancel_reason != _PARENT_REVOKED
            and task.spec.origin_matches and not task.spec.requires_authorization
            and not self._authority.is_managed(task.spec)
            and not task.needs_reconciliation
        )

    async def retry(self, task_id: str) -> BackgroundTask | None:
        """Re-queue a terminal task as a new attempt.

        Only ``FAILED`` and ``CANCELLED`` rows may be retried; the
        attempt counter is bumped and the row is reset to ``PENDING``.
        Returns the updated task, or ``None`` if the task is unknown or
        not in a retriable state.
        """
        async with self._admission_lock:
            self._require_accepting_work()
            task = await self._store.get_task(task_id)
            if task is None or not self.can_retry(task):
                return None
            self._assert_admitted(task_id=task.task_id, spec=task.spec)
            previous = task.status
            task.status = BackgroundTaskStatus.PENDING
            task.attempt_index += 1
            task.error = None
            task.cancel_reason = None
            task.summary = None
            task.result_payload = {}
            task.started_at = None
            task.finished_at = None
            task.updated_at = self._clock() if self._clock is not None else time.time()
            if not await self._store.persist_attempt_transition(
                task,
                BackgroundTaskEvent.transition(
                    task_id=task.task_id,
                    attempt_index=task.attempt_index,
                    from_status=previous,
                    to_status=BackgroundTaskStatus.PENDING,
                    message="retry",
                ),
            ):
                return None
            assert self._queue is not None
            self._queue.put_nowait(task.task_id)
        return task

    def _assert_admitted(
        self,
        *,
        task_id: str | None,
        spec: BackgroundTaskSpec,
    ) -> None:
        if any(
            scope.matches(task_id=task_id, spec=spec) for scope in self._admission_scopes.values()
        ):
            raise BackgroundTaskAdmissionBlockedError(
                "Background task belongs to a conversation being deleted"
            )

    def list_active(self) -> list[str]:
        """Return task ids currently occupying a concurrency slot."""
        return [task_id for task_id, entry in self._running.items() if entry.owns_slot]

    def active_count(self) -> int:
        return sum(entry.owns_slot for entry in self._running.values())

    # ------------------------------------------------------------------
    # Dispatcher loop
    # ------------------------------------------------------------------

    async def _dispatch_loop(self) -> None:
        assert self._queue is not None
        assert self._semaphore is not None
        assert self._executor is not None
        while True:
            task_id = await self._queue.get()
            if self._stopping:
                return
            # A pending task may have been cancelled before we reached
            # it; re-read the authoritative status from the store.
            latest = await self._store.get_task(task_id)
            if latest is None or latest.status != BackgroundTaskStatus.PENDING:
                continue
            if latest.task_id in self._running:
                continue
            await self._semaphore.acquire()
            transferred = False
            try:
                if self._stopping:
                    return
                latest = await self._store.get_task(task_id)
                if latest is None or latest.status != BackgroundTaskStatus.PENDING or task_id in self._running:
                    continue
                group = latest.spec.serial_task_ids
                if group and await self._store.next_serial_task(group) != task_id:
                    continue
                entry = ActiveAttempt(latest, self._semaphore, self._store, self._clock or time.time)
                entry.runner = asyncio.create_task(self._run_attempt(entry), name=f"background-task:{task_id}")
                self._running[task_id] = entry
                transferred = True
            finally:
                if not transferred:
                    self._semaphore.release()

    async def _run_attempt(self, entry: ActiveAttempt) -> BackgroundTask:
        assert self._executor is not None
        task = entry.task
        try:
            self._authority.bind(task, grant=self._dispatch_checks.pop(task.task_id, None))
            finished = await self._executor.execute(task, entry.token)
            entry.close()
            if finished.status in TERMINAL_BACKGROUND_TASK_STATUSES:
                await self._notify_listeners(finished)
            return finished
        finally:
            self._running.pop(task.task_id, None)
            entry.close()
            # A retry may be admitted after the old attempt becomes durable
            # terminal but before its slow terminal listeners return. The
            # dispatcher consumes and skips that retry while this task is
            # still registered in ``_running``. Re-read durable state after
            # unregistering so the pending attempt cannot lose its wake-up.
            if not self._stopping and self._queue is not None:
                try:
                    latest = await self._store.get_task(task.task_id)
                except Exception:  # noqa: BLE001 - preserve attempt outcome
                    logger.exception(
                        "failed to recover pending retry after attempt exit",
                        bg_task_id=task.task_id,
                    )
                else:
                    if latest is not None and latest.status == BackgroundTaskStatus.PENDING:
                        self._queue.put_nowait(latest.task_id)

    # ------------------------------------------------------------------
    # Listeners
    # ------------------------------------------------------------------

    def _schedule_terminal_notification(self, task: BackgroundTask) -> None:
        key = (task.task_id, int(task.attempt_index))
        existing = self._terminal_notifications.get(key)
        if existing is not None and not existing.done():
            return
        notification = asyncio.create_task(
            self._notify_listeners(task),
            name=f"background-task-notification:{task.task_id}:{task.attempt_index}",
        )
        self._terminal_notifications[key] = notification

        def discard(done: asyncio.Task[None]) -> None:
            if self._terminal_notifications.get(key) is done:
                self._terminal_notifications.pop(key, None)

        notification.add_done_callback(discard)

    async def _schedule_attempt_notification(self, task: BackgroundTask) -> None:
        """Schedule attempt-derived projections without blocking task execution."""

        snapshot = deepcopy(task)
        key = (snapshot.task_id, int(snapshot.attempt_index))
        existing = self._attempt_notifications.get(key)
        if existing is not None and not existing.done():
            return
        notification = asyncio.create_task(
            self._notify_attempt_listeners(snapshot),
            name=(
                "background-attempt-notification:" f"{snapshot.task_id}:{snapshot.attempt_index}"
            ),
        )
        self._attempt_notifications[key] = notification

        def discard(done: asyncio.Task[None]) -> None:
            if self._attempt_notifications.get(key) is done:
                self._attempt_notifications.pop(key, None)

        notification.add_done_callback(discard)

    def add_listener(self, listener: BackgroundTaskListener) -> None:
        """Register a terminal-state listener.

        Listeners fire after each attempt reaches ``SUCCEEDED``,
        ``FAILED`` or ``CANCELLED``. They are invoked in registration
        order; one listener raising does not block the others.
        """
        if listener in self._listeners:
            return
        self._listeners.append(listener)

    def remove_listener(self, listener: BackgroundTaskListener) -> None:
        """Deregister a previously-added listener. No-op if unknown."""
        try:
            self._listeners.remove(listener)
        except ValueError:
            return

    def add_attempt_listener(
        self,
        listener: BackgroundTaskAttemptListener,
    ) -> None:
        """Register a listener for each durably started task attempt."""

        if listener not in self._attempt_listeners:
            self._attempt_listeners.append(listener)

    def remove_attempt_listener(
        self,
        listener: BackgroundTaskAttemptListener,
    ) -> None:
        """Deregister one attempt-start listener."""

        try:
            self._attempt_listeners.remove(listener)
        except ValueError:
            return

    async def _notify_attempt_listeners(self, task: BackgroundTask) -> None:
        for listener in list(self._attempt_listeners):
            try:
                await listener(task)
            except Exception:  # noqa: BLE001 - listener isolation
                logger.exception(
                    "background task attempt listener raised",
                    bg_task_id=task.task_id,
                    bg_attempt=task.attempt_index,
                )

    async def _notify_listeners(self, task: BackgroundTask) -> None:
        group = task.spec.serial_task_ids
        if group and self.accepting_work and self._queue is not None:
            next_id = await self._store.next_serial_task(group)
            if next_id is not None:
                self._queue.put_nowait(next_id)
        for listener in list(self._listeners):
            try:
                await listener(task)
            except Exception:  # noqa: BLE001 - listener isolation
                logger.exception(
                    "background task listener raised",
                    bg_task_id=task.task_id,
                    status=task.status.value,
                )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _require_started(self) -> None:
        if not self._started:
            raise RuntimeError("BackgroundTaskManager has not been started. Call start() first.")
