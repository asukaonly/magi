"""Durable projection and follow-up queue helpers for the L2 pipeline."""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Protocol

from ....core.logger import get_logger
from ..models import L2BatchJob
from ..store import L2CognitionStore
from .projection import ProjectionJobConsumer

logger = get_logger(__name__)

DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS = 0.2
# SQLite primary result codes are independent of Python's exported constants.
_SQLITE_BUSY_PRIMARY_CODE = 5
_SQLITE_LOCKED_PRIMARY_CODE = 6


class _L2PipelineQueueHostProtocol(Protocol):
    _projection_handoff_callback: Callable[[], Awaitable[int]] | None
    _cognition_store: L2CognitionStore | None
    _extract_queue: asyncio.Queue[L2BatchJob | None]
    _reconcile_queue: asyncio.Queue[list[str] | None]
    _snapshot_queue: asyncio.Queue[list[str] | None]
    _session_touched_entities: dict[str, set[str]]
    _batch_flush_interval_seconds: int
    _projection_consumer: ProjectionJobConsumer
    _stats: Any

    def _increment_bucket(self, bucket: dict[str, int], key: str | None) -> None: ...

    def _memory_operation_guard(self) -> Any: ...


class L2PipelineQueueMixin:
    """Own durable projection claiming and process-local worker queues."""

    async def enqueue_entities(self, entity_ids: list[str]) -> bool:
        host = self._queue_host()
        normalized = sorted(
            {entity_id.strip() for entity_id in entity_ids if entity_id and entity_id.strip()}
        )
        if not normalized or host._cognition_store is None:
            return False
        await host._reconcile_queue.put(normalized)
        host._stats.reconcile_enqueued += 1
        return True

    async def enqueue_snapshot_refresh(self, entity_ids: list[str]) -> bool:
        host = self._queue_host()
        normalized = sorted(
            {entity_id.strip() for entity_id in entity_ids if entity_id and entity_id.strip()}
        )
        if not normalized or host._cognition_store is None:
            return False
        await host._snapshot_queue.put(normalized)
        host._stats.snapshot_enqueued += 1
        return True

    async def flush_session(self, session_id: str) -> list[str]:
        """Enqueue reconciliation for entities touched during a completed session."""
        host = self._queue_host()
        if not session_id or host._cognition_store is None:
            return []

        accumulated = sorted(host._session_touched_entities.pop(session_id, set()))
        if accumulated:
            logger.info(
                "L2 session-end review enqueued",
                session_id=session_id,
                entity_count=len(accumulated),
            )
            expired_count = await host._cognition_store.expire_session_decay_assertions(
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
        host = self._queue_host()
        if host._cognition_store is None:
            return 0
        await self._drain_projection_handoffs()
        batch_count = await host._projection_consumer.claim(force=True)
        if batch_count:
            logger.info(
                "L2 manual durable projection flush enqueued",
                batch_count=batch_count,
            )
        return int(batch_count)

    def _accumulate_session_entities(
        self,
        session_id: str | None,
        entity_ids: list[str],
    ) -> None:
        if not session_id or not entity_ids:
            return
        host = self._queue_host()
        bucket = host._session_touched_entities.get(session_id)
        if bucket is None:
            bucket = set()
            host._session_touched_entities[session_id] = bucket
        bucket.update(entity_ids)

    def get_statistics(self) -> dict[str, Any]:
        return asdict(self._queue_host()._stats)

    async def _run_flush_worker(self) -> None:
        host = self._queue_host()
        poll_interval = DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS
        while host._stats.is_running:
            try:
                await asyncio.sleep(poll_interval)
            except asyncio.CancelledError:
                break
            try:
                async with host._memory_operation_guard():
                    await self._drain_projection_handoffs()
                    await host._projection_consumer.claim()
            except sqlite3.OperationalError as exc:
                # Extended SQLite result codes keep the primary code in the low byte.
                primary_code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
                if primary_code not in {_SQLITE_BUSY_PRIMARY_CODE, _SQLITE_LOCKED_PRIMARY_CODE}:
                    raise
                logger.warning("L2 projection polling deferred by database contention", exc_info=True)

    async def _drain_projection_handoffs(self) -> None:
        callback = self._queue_host()._projection_handoff_callback
        if callback is not None:
            try:
                await callback()
            except Exception:
                logger.warning("L1 cognition handoff recovery failed", exc_info=True)

    async def _enqueue_extract_job(self, job: L2BatchJob) -> None:
        host = self._queue_host()
        if not job.projection_leases:
            raise ValueError("L2 extract jobs require durable projection leases")
        await host._extract_queue.put(job)
        host._stats.extract_enqueued += 1

    def _record_batch_flush(self, job: L2BatchJob) -> None:
        host = self._queue_host()
        host._stats.batch_flush_count += 1
        host._increment_bucket(host._stats.batch_flush_by_reason, job.flush_reason)
        previous_flushes = host._stats.batch_flush_count - 1
        host._stats.avg_batch_event_count = self._rolling_average(
            current_average=host._stats.avg_batch_event_count,
            previous_count=previous_flushes,
            new_value=float(len(job.events)),
        )
        host._stats.avg_batch_estimated_tokens = self._rolling_average(
            current_average=host._stats.avg_batch_estimated_tokens,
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

    def _queue_host(self) -> _L2PipelineQueueHostProtocol:
        return self  # type: ignore[return-value]


__all__ = [
    "DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS",
    "L2PipelineQueueMixin",
]
