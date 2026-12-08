"""Process-local notifications for durable queue consumers on different loops."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass


@dataclass(slots=True)
class QueuePoll:
    """One consumer's notification generation and earliest durable deadline."""

    generation: int
    due_at: float | None = None


class QueueWakeup:
    """Wake consumers after a commit, including one racing with an empty claim."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._generation = 0
        self._waiters: set[asyncio.Future[None]] = set()

    def snapshot(self) -> QueuePoll:
        with self._lock:
            return QueuePoll(self._generation)

    def notify(self) -> None:
        with self._lock:
            self._generation += 1
            waiters = tuple(self._waiters)
            self._waiters.clear()
        for waiter in waiters:
            try:
                waiter.get_loop().call_soon_threadsafe(self._finish, waiter)
            except RuntimeError:
                # A worker loop closed after unregistering the consumer.
                pass

    @staticmethod
    def _finish(waiter: asyncio.Future[None]) -> None:
        if not waiter.done():
            waiter.set_result(None)

    async def wait(self, poll: QueuePoll, timeout: float) -> None:
        waiter = asyncio.get_running_loop().create_future()
        with self._lock:
            if poll.generation != self._generation:
                return
            self._waiters.add(waiter)
        try:
            if poll.due_at is not None:
                timeout = min(timeout, max(0.0, poll.due_at - time.time()))
            await asyncio.wait_for(waiter, timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            with self._lock:
                self._waiters.discard(waiter)


# SQLite remains authoritative across restarts and independent processes.
DURABLE_QUEUE_RECHECK_SECONDS = 10.0
runtime_commands_ready = QueueWakeup()
plugin_ingress_ready = QueueWakeup()
source_sync_ready = QueueWakeup()
