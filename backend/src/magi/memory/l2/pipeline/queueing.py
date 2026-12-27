"""Durable projection and follow-up queue helpers for the L2 pipeline."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues

from ....core.logger import get_logger
from ..models import L2BatchJob

logger = get_logger(__name__)

DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS = 10.0
_SQLITE_BUSY_PRIMARY_CODE = 5
_SQLITE_LOCKED_PRIMARY_CODE = 6


@dataclass(eq=False)
class ProjectionQueues:
    """Own durable projection claiming and process-local worker queues."""

    state: PipelineState
    values: ProjectionValues
    projection_delay: Callable[[], float] | None = None

    async def enqueue_entities(self, entity_ids: list[str]) -> bool:
        if self.state.cognition_store is None:
            return False
        added = self.state.reconcile_queue.enqueue(entity_ids)
        if added:
            self.state.stats.reconcile_enqueued += 1
        return added is not None

    async def enqueue_snapshot_refresh(self, entity_ids: list[str]) -> bool:
        if self.state.cognition_store is None:
            return False
        added = self.state.snapshot_queue.enqueue(entity_ids)
        if added:
            self.state.stats.snapshot_enqueued += 1
        return added is not None

    async def flush_session(self, session_id: str) -> list[str]:
        """Enqueue reconciliation for entities touched during a completed session."""
        if not session_id or self.state.cognition_store is None:
            return []

        accumulated: list[str] = await self.state.session_entities.take(session_id)
        if accumulated:
            logger.info(
                "L2 session-end review enqueued",
                session_id=session_id,
                entity_count=len(accumulated),
            )
            expired_count = await self.state.cognition_store.expire_session_decay_assertions(
                entity_ids=accumulated,
            )
            if expired_count:
                logger.info(
                    "L2 session-end tentative assertions expired",
                    session_id=session_id,
                    expired_count=expired_count,
                )
            await self.enqueue_entities(accumulated)
            await self.enqueue_snapshot_refresh(accumulated)
        return accumulated

    async def flush_pending_projection_jobs(self) -> int:
        """Claim one bounded set of pending durable projection jobs."""
        if self.state.cognition_store is None:
            return 0
        await self._drain_projection_handoffs()
        batch_count = await self._claim_with_capacity(force=True)
        if batch_count:
            logger.info(
                "L2 manual durable projection flush enqueued",
                batch_count=batch_count,
            )
        return int(batch_count)

    async def _claim_with_capacity(self, *, force: bool = False) -> int:
        async with self.state.claim_lock:
            queue = self.state.extract_queue
            capacity = queue.maxsize - queue.qsize()
            if capacity <= 0:
                return 0
            claimed: int = await self.state.projection_consumer.claim(limit=capacity, force=force)
            return claimed

    async def accumulate_session_entities(
        self,
        session_id: str | None,
        entity_ids: list[str],
    ) -> None:
        if not session_id or not entity_ids:
            return
        await self.state.session_entities.add(session_id, entity_ids)

    def get_statistics(self) -> dict[str, Any]:
        return asdict(self.state.stats)

    def _worker_stopping(self) -> bool:
        """Keep a stopped worker out of the next memory guard during an exclusive clear."""
        return self.state.flush_worker is not None and not self.state.stats.is_running

    async def _wait_for_capacity(self) -> None:
        """Drain durable handoffs on notification. Never sleep under a guard."""
        wakeup = self.state.projection_wakeup
        # Slow drains can outlive the scheduler's probe history. Bound this
        # poll independently so repeated hints cannot prevent a claim.
        deadline = time.monotonic() + DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS
        while self.projection_delay and (delay := self.projection_delay()) > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            # One short capacity tick bounds handoff latency and avoids spinning
            # when many arrivals notify a single constrained model.
            await asyncio.sleep(min(delay, remaining))
            if self._worker_stopping():
                return
            if wakeup.is_set():
                wakeup.clear()
                async with self.state.memory_operation_guard():
                    await self._drain_projection_handoffs()
                if self._worker_stopping():
                    return

    async def _poll_projection_jobs(self) -> float:
        async with self.state.memory_operation_guard():
            await self._drain_projection_handoffs()
        if self._worker_stopping() or self.state.extract_queue.full():
            return DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS

        started = time.monotonic()
        await self._wait_for_capacity()
        if self._worker_stopping():
            return DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS
        deferred_ms = round((time.monotonic() - started) * 1000)
        async with self.state.memory_operation_guard():
            claimed = await self._claim_with_capacity()
            if claimed and deferred_ms:
                logger.info(
                    "L2 projection resumed after foreground activity",
                    deferred_ms=deferred_ms,
                    batch_count=claimed,
                )
            if not self.state.extract_queue.full():
                if claimed:
                    self.state.projection_wakeup.set()
                deadline: float | None = self.state.projection_consumer.next_claim_at
                if deadline is not None:
                    return min(DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS, max(0.0, deadline - time.time()))
        return DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS

    async def run_flush_worker(self) -> None:
        wakeup = self.state.projection_wakeup
        while self.state.stats.is_running:
            wakeup.clear()
            try:
                poll_interval = await self._poll_projection_jobs()
            except sqlite3.OperationalError as exc:
                # Extended SQLite result codes keep the primary code in the low byte.
                primary_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                if primary_code not in {_SQLITE_BUSY_PRIMARY_CODE, _SQLITE_LOCKED_PRIMARY_CODE}:
                    raise
                logger.warning("L2 projection polling deferred by database contention", exc_info=True)
                poll_interval = 0.2
            if self.state.stats.is_running:
                timer = asyncio.get_running_loop().call_later(poll_interval, wakeup.set)
                try:
                    await wakeup.wait()
                finally:
                    timer.cancel()

    async def _drain_projection_handoffs(self) -> None:
        callback = self.state.projection_handoff_callback
        if callback is not None:
            try:
                await callback()
            except Exception:
                logger.warning("L1 cognition handoff recovery failed", exc_info=True)

    async def enqueue_extract_job(self, job: L2BatchJob) -> None:
        if not job.projection_leases:
            raise ValueError("L2 extract jobs require durable projection leases")
        await self.state.extract_queue.put(job)
        self.state.stats.extract_enqueued += 1

    def record_batch_flush(self, job: L2BatchJob) -> None:
        self.state.stats.batch_flush_count += 1
        self.values.increment_bucket(self.state.stats.batch_flush_by_reason, job.flush_reason)
        previous_flushes = self.state.stats.batch_flush_count - 1
        self.state.stats.avg_batch_event_count = self._rolling_average(
            current_average=self.state.stats.avg_batch_event_count,
            previous_count=previous_flushes,
            new_value=float(len(job.events)),
        )
        self.state.stats.avg_batch_estimated_tokens = self._rolling_average(
            current_average=self.state.stats.avg_batch_estimated_tokens,
            previous_count=previous_flushes,
            new_value=float(job.estimated_tokens),
        )

    def _rolling_average(
        self,
        *,
        current_average: float,
        previous_count: int,
        new_value: float,
    ) -> float:
        if previous_count <= 0:
            return new_value
        return ((current_average * previous_count) + new_value) / float(previous_count + 1)
