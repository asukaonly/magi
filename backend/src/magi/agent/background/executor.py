"""Runs a single BackgroundTask attempt to completion.

The executor owns durable transitions and the wall-clock budget of each
attempt. The manager supplies the default. An explicit task duration
overrides it. Pending queue time and terminal persistence are outside the
execution deadline.

Contract: ``run_fn(task, cancel_token)`` must

* poll ``cancel_token`` cooperatively (the standard pattern is to pass
  it to :meth:`FunctionCallingOrchestrator.run`),
* return a :class:`BackgroundTaskRunResult` on success,
* raise :class:`asyncio.CancelledError` if it observed a cancel request,
* raise any other exception to signal failure.

The executor translates these into durable state + event rows.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import structlog

from magi.control.cancel import CancelToken, EventCancelToken
from magi_plugin_sdk.deadline import Deadline
from magi.llm.background_budget import unattended_model_scope
from magi.core.model_priority import model_priority_scope
from ..execution.failures import execution_failure_code
from .contracts import (
    BackgroundTask,
    BackgroundTaskEvent,
    BackgroundTaskStatus,
)
from .store import BackgroundTaskStore

__all__ = [
    "BackgroundTaskExecutor",
    "BackgroundTaskRunFn",
    "BackgroundTaskRunResult",
]


logger = structlog.get_logger(__name__)


@dataclass(slots=True)
class BackgroundTaskRunResult:
    """Validated business outcome returned by a ``run_fn``."""

    summary: str | None = None
    result_payload: dict[str, Any] = field(default_factory=dict)
    status: BackgroundTaskStatus = BackgroundTaskStatus.SUCCEEDED
    error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {BackgroundTaskStatus.SUCCEEDED, BackgroundTaskStatus.PARTIAL, BackgroundTaskStatus.FAILED}:
            raise ValueError("Background result requires a terminal business status")
        if (self.status is BackgroundTaskStatus.FAILED) != bool(self.error):
            raise ValueError("Only failed results must have an error")


BackgroundTaskRunFn = Callable[
    [BackgroundTask, CancelToken], Awaitable[BackgroundTaskRunResult]
]
BackgroundTaskAttemptStartedFn = Callable[[BackgroundTask], Awaitable[None]]


class BackgroundTaskExecutor:
    """Executes one :class:`BackgroundTask` attempt and persists its lifecycle."""

    def __init__(
        self,
        *,
        store: BackgroundTaskStore,
        run_fn: BackgroundTaskRunFn,
        default_timeout_seconds: int,
        clock: Callable[[], float] = time.time,
        on_attempt_started: BackgroundTaskAttemptStartedFn | None = None,
    ) -> None:
        self._store = store
        self._run_fn = run_fn
        self._clock = clock
        self._default_timeout_seconds = default_timeout_seconds
        self._on_attempt_started = on_attempt_started

    async def execute(
        self,
        task: BackgroundTask,
        cancel_token: EventCancelToken,
    ) -> BackgroundTask:
        """Run ``task`` to a terminal state. Mutates ``task`` in place.

        ``cancel_token`` is an :class:`EventCancelToken` because the
        executor needs to distinguish "the caller requested cancellation
        before we even reached a terminal state" from arbitrary other
        exceptions. Pass a fresh token per attempt.
        """
        if not await self._transition_to_running(task):
            latest = await self._store.get_task(task.task_id)
            if latest is None:
                raise RuntimeError(
                    "Background task disappeared before attempt start"
                )
            if latest.status in BackgroundTaskStatus.terminal():
                return latest
            raise RuntimeError(
                "Background task attempt could not start from its durable state"
            )

        async def run() -> BackgroundTaskRunResult:
            await task.spec.verify_access()
            if self._on_attempt_started is not None:
                await self._on_attempt_started(task)
                await task.spec.verify_access()
            result = await self._run_fn(task, cancel_token)
            await task.spec.verify_access()
            return result

        try:
            seconds = task.spec.timeout_seconds
            if seconds is None:
                seconds = self._default_timeout_seconds
            with model_priority_scope(task.spec.model_priority), unattended_model_scope(task.spec.unattended_origin):
                result = await Deadline.after(seconds, source="background_attempt").run(run)
        except asyncio.CancelledError:
            await self._transition_to_cancelled(
                task, reason=cancel_token.reason or "cancelled"
            )
            # Swallow: the cancellation is a terminal state of this
            # attempt; the enclosing asyncio task finishes normally so
            # the manager can collect its result.
            return task
        except asyncio.TimeoutError:
            if await cancel_token.is_cancelled():
                await self._transition_to_cancelled(task, reason=cancel_token.reason or "cancelled")
            else:
                await self._transition_to_failed(task, reason="timeout")
            return task
        except Exception as exc:  # noqa: BLE001 - terminal catch
            reason = execution_failure_code(exc)
            logger.error(
                "background task failed",
                error_type=type(exc).__name__,
                bg_task_id=task.task_id,
                bg_attempt=task.attempt_index,
                reason=reason,
            )
            await self._transition_to_failed(task, reason=reason)
            return task

        if await cancel_token.is_cancelled():
            # The run_fn completed normally but a cancel was observed
            # concurrently (e.g. checked between the last probe and
            # return). Treat the attempt as cancelled so the UI reflects
            # user intent.
            task.retain_interrupted_counts(result.result_payload)
            await self._transition_to_cancelled(
                task, reason=cancel_token.reason or "cancelled"
            )
            return task

        await self._persist_result(task, result)
        return task

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------

    async def _transition_to_running(self, task: BackgroundTask) -> bool:
        previous = task.status
        now = self._clock()
        task.status = BackgroundTaskStatus.RUNNING
        task.started_at = now
        task.updated_at = now
        task.error = None
        task.cancel_reason = None
        return await self._store.persist_attempt_transition(
            task,
            BackgroundTaskEvent.transition(
                task_id=task.task_id,
                attempt_index=task.attempt_index,
                from_status=previous,
                to_status=BackgroundTaskStatus.RUNNING,
            ),
        )

    async def _persist_result(
        self,
        task: BackgroundTask,
        result: BackgroundTaskRunResult,
    ) -> None:
        previous = task.status
        now = self._clock()
        task.status = result.status
        task.error = result.error
        task.summary = result.summary
        task.result_payload = dict(result.result_payload or {})
        task.finished_at = now
        task.updated_at = now
        await self._store.persist_terminal_transition(
            task,
            BackgroundTaskEvent.transition(
                task_id=task.task_id,
                attempt_index=task.attempt_index,
                from_status=previous,
                to_status=result.status,
                message=result.error or "",
            ),
        )

    async def _transition_to_failed(
        self, task: BackgroundTask, *, reason: str
    ) -> None:
        await self._persist_result(
            task, BackgroundTaskRunResult(status=BackgroundTaskStatus.FAILED, error=reason)
        )

    async def _transition_to_cancelled(
        self, task: BackgroundTask, *, reason: str
    ) -> None:
        previous = task.status
        now = self._clock()
        task.status = BackgroundTaskStatus.CANCELLED
        task.cancel_reason = reason
        task.finished_at = now
        task.updated_at = now
        await self._store.persist_terminal_transition(
            task,
            BackgroundTaskEvent.transition(
                task_id=task.task_id,
                attempt_index=task.attempt_index,
                from_status=previous,
                to_status=BackgroundTaskStatus.CANCELLED,
                message=reason,
            ),
        )
