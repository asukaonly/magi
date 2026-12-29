"""Own a background attempt's execution slot across brokered user questions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import Callable

from magi.control.cancel import EventCancelToken
from magi.core.async_cleanup import finish_cleanup
from magi_plugin_sdk.deadline import remaining_seconds

from .contracts import BackgroundTask, BackgroundTaskEvent, BackgroundTaskStatus
from .store import BackgroundTaskStore


@dataclass(slots=True)
class ActiveAttempt:
    """The dispatcher transfers one acquired permit to this attempt."""

    task: BackgroundTask
    slots: asyncio.BoundedSemaphore
    store: BackgroundTaskStore
    clock: Callable[[], float]
    token: EventCancelToken = field(default_factory=EventCancelToken)
    runner: asyncio.Task[BackgroundTask] = field(init=False)
    owns_slot: bool = field(default=True, init=False)
    _question: str | None = field(default=None, init=False)
    _changing: bool = field(default=False, init=False)
    _closed: bool = field(default=False, init=False)
    _acquiring: asyncio.Task[None] | None = field(default=None, init=False)

    def cancel(self, reason: str) -> None:
        self.token.cancel(reason)
        if self._acquiring is not None:
            self._acquiring.cancel()

    def close(self) -> None:
        self._closed = True
        if self._acquiring is not None:
            self._acquiring.cancel()
        self._release()

    def _release(self) -> None:
        if self.owns_slot:
            self.owns_slot = False
            self.slots.release()

    async def suspend(self, request_id: str, reason: str) -> bool:
        """Publish a durable wait before letting the dispatcher reuse the slot."""
        if not request_id or self._closed or self._changing or not self.owns_slot:
            return False
        self._changing = True
        try:
            if not await self._transition(BackgroundTaskStatus.SUSPENDED_WAITING_USER, reason):
                return False
            self._question = request_id
            self._release()
            return True
        finally:
            self._changing = False

    async def _take(self) -> None:
        await self.slots.acquire()
        self.owns_slot = True

    async def resume(self, request_id: str) -> bool:
        """Reacquire exactly once, reauthorize and fence stale or cancelled attempts."""
        if not request_id or self._closed or self._changing or self._question != request_id:
            return False
        if await self.token.is_cancelled():
            return False
        self._changing = True
        try:
            timeout = remaining_seconds()
            self._acquiring = asyncio.create_task(self._take())
            try:
                await asyncio.wait_for(self._acquiring, timeout=timeout)
            finally:
                self._acquiring = None
            if self._closed or await self.token.is_cancelled():
                return False
            await self.task.spec.verify_access()
            if not await finish_cleanup(self._transition(BackgroundTaskStatus.RUNNING, "resumed_from_wait")):
                self.cancel("background_wait_invalidated")
                return False
            self._question = None
            return True
        except (asyncio.TimeoutError, asyncio.CancelledError):
            # The executor distinguishes an expired deadline from an explicit stop.
            raise
        except Exception:
            self.cancel("background_readmission_interrupted")
            raise
        finally:
            if self._question is not None:
                self._release()
            self._changing = False

    async def _transition(self, target: BackgroundTaskStatus, reason: str) -> bool:
        if self._closed or await self.token.is_cancelled():
            return False
        previous = self.task.status
        expected = (
            BackgroundTaskStatus.RUNNING
            if target is BackgroundTaskStatus.SUSPENDED_WAITING_USER else BackgroundTaskStatus.SUSPENDED_WAITING_USER
        )
        if previous is not expected:
            return False
        now = self.clock()
        saved = await self.store.persist_attempt_transition(
            replace(self.task, status=target, updated_at=now),
            BackgroundTaskEvent.transition(
                task_id=self.task.task_id, attempt_index=self.task.attempt_index,
                from_status=previous, to_status=target, message=reason,
            ),
        )
        if not saved or self._closed or self.task.status is not previous or await self.token.is_cancelled():
            return False
        self.task.status = target
        self.task.updated_at = now
        return True
