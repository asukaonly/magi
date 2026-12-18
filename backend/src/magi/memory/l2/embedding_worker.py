"""Supervised, clear-aware drain loop shared by independent L2 vector owners."""

from __future__ import annotations

import asyncio
from typing import Any, Callable, Protocol

from ...core.logger import get_logger
from ..operation_barrier import optional_operation_guard

logger = get_logger(__name__)


class EmbeddingDrainer(Protocol):
    async def drain_once(self, *, batch_limit: int, raise_on_error: bool) -> int: ...


class L2EmbeddingWorker:
    """Use a wake-up hint for latency and a periodic scan for crash recovery."""

    def __init__(
        self,
        *,
        drainer: EmbeddingDrainer,
        coalesce_seconds: float = 0.0,
        idle_interval_seconds: float = 30.0,
        pending_event: asyncio.Event | None = None,
        batch_limit: int = 200,
    ) -> None:
        self._drainer = drainer
        self._coalesce = coalesce_seconds
        self._pending = pending_event or asyncio.Event()
        self._idle_interval = max(0.01, float(idle_interval_seconds))
        self._batch_limit = int(batch_limit)
        self._running = False
        self._task: asyncio.Task | None = None
        self._operation_guard_factory: Callable[[], Any] | None = None

    def set_operation_guard_factory(self, factory: Callable[[], Any]) -> None:
        """Bind the unified clear barrier used by each drain batch."""
        self._operation_guard_factory = factory

    @property
    def running(self) -> bool:
        return self._running

    def wake(self) -> None:
        self._pending.set()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        backoff = self._idle_interval
        while self._running:
            if self._coalesce and self._pending.is_set():
                await asyncio.sleep(self._coalesce)
            self._pending.clear()
            try:
                async with optional_operation_guard(self._operation_guard_factory):
                    n = await self._drainer.drain_once(batch_limit=self._batch_limit, raise_on_error=True)
                backoff = self._idle_interval
                if n >= self._batch_limit:
                    continue  # likely more pending — drain again immediately
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("%s drain failed: %s", type(self._drainer).__name__, type(exc).__name__)
                backoff = min(backoff * 6, 300.0)
                await asyncio.sleep(backoff)
                continue
            try:
                await asyncio.wait_for(self._pending.wait(), timeout=self._idle_interval)
            except asyncio.TimeoutError:
                pass
