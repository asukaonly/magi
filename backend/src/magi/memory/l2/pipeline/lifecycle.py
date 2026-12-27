"""Lifecycle, defaults, and runtime state setup for L2Pipeline."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from magi.memory.l2.pipeline.entities.side_effects import EntityLinks
from magi.memory.l2.pipeline.queueing import ProjectionQueues
from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.workers import ProjectionWorkers

from ....core.logger import get_logger
from .buffers import EntityReviewQueue, ExtractionQueue
from .projection import ProjectionJobConsumer
from .projection_batches import ProjectionBatchBuilder
from .state import (
    DEFAULT_L2_PROJECTION_CLAIM_LIMIT,
    DEFAULT_L2_PROJECTION_HEARTBEAT_INTERVAL_SECONDS,
    DEFAULT_L2_PROJECTION_STALE_QUEUED_TIMEOUT_SECONDS,
    DEFAULT_L2_PROJECTION_STALE_RUNNING_TIMEOUT_SECONDS,
    L2PipelineStats,
)

logger = get_logger(__name__)


@dataclass(eq=False)
class PipelineLifecycle:
    """Own L2 pipeline runtime state initialization and lifecycle hooks."""

    links: EntityLinks
    queues: ProjectionQueues
    state: PipelineState
    workers: ProjectionWorkers

    async def start(self) -> None:
        if self.state.stats.is_running or self.state.cognition_store is None:
            return

        self.state.lifecycle_epoch += 1
        start_epoch = self.state.lifecycle_epoch
        self.state.stats.is_running = True
        try:
            if self.state.l1_store is not None:
                clear_generation = await self.state.cognition_store.current_clear_generation()
                await self.state.l1_store.align_entity_link_projection_clear_generation(
                    clear_generation
                )
            recovered_count = await self.state.projection_consumer.recover_foreign_attempts()
        except BaseException:
            if self.state.lifecycle_epoch == start_epoch:
                self.state.stats.is_running = False
            raise
        if self.state.lifecycle_epoch != start_epoch or not self.state.stats.is_running:
            return
        if recovered_count:
            logger.info(
                "L2 projection attempts recovered on startup",
                consumer_name=self.state.projection_consumer.name,
                recovered_count=recovered_count,
            )
        await self.links.drain_event_entity_link_outbox()
        self.state.extract_workers = [
            asyncio.create_task(self.workers.run_extract_worker())
            for _ in range(self.state.extract_worker_count)
        ]
        self.state.flush_worker = asyncio.create_task(self.queues.run_flush_worker())
        self.state.reconcile_worker = asyncio.create_task(self.workers.run_reconcile_worker())
        self.state.snapshot_worker = asyncio.create_task(self.workers.run_snapshot_worker())

    async def shutdown(self) -> None:
        if not self.state.stats.is_running:
            await self.state.session_entities.clear()
            return

        self.state.lifecycle_epoch += 1
        self.state.stats.is_running = False
        if self.state.flush_worker is not None:
            self.state.flush_worker.cancel()
            try:
                await self.state.flush_worker
            except asyncio.CancelledError:
                pass
        # Producers must finish before their downstream consumers stop.
        for queue, workers in (
            (self.state.extract_queue, self.state.extract_workers),
            (self.state.reconcile_queue, [self.state.reconcile_worker]),
            (self.state.snapshot_queue, [self.state.snapshot_worker]),
        ):
            for worker in workers:
                if worker is not None:
                    await queue.put(None)
            for worker in workers:
                if worker is None:
                    continue
                try:
                    await worker
                except asyncio.CancelledError:
                    pass

        await self.state.session_entities.clear()
        self.state.extract_workers = []
        self.state.flush_worker = None
        self.state.reconcile_worker = None
        self.state.snapshot_worker = None

    async def abort_for_clear(self) -> None:
        """Cancel workers and discard pending work without flushing it."""
        self.state.lifecycle_epoch += 1
        self.state.stats.is_running = False
        workers = [
            *self.state.extract_workers,
            self.state.flush_worker,
            self.state.reconcile_worker,
            self.state.snapshot_worker,
        ]
        interrupted = tuple(self.workers.active_attempts.values())
        for worker in workers:
            if worker is not None and not worker.done():
                worker.cancel()
        await asyncio.gather(
            *(worker for worker in workers if worker is not None),
            return_exceptions=True,
        )
        # Also used for non-destructive snapshots. Only the exclusive owner
        # releases interrupted leases, after all workers and heartbeats stop.
        if self.state.cognition_store is not None:
            for leases in interrupted:
                await self.state.cognition_store.projection_jobs.defer_projection_jobs(
                    leases, until=0.0, reason="projection_interrupted",
                )
        self.state.extract_workers = []
        self.state.flush_worker = None
        self.state.reconcile_worker = None
        self.state.snapshot_worker = None

    async def reset_after_clear(self) -> None:
        """Discard all process-local pipeline state after a destructive clear."""
        if self.state.stats.is_running:
            raise RuntimeError("L2 pipeline must be stopped before reset")
        self.state.lifecycle_epoch += 1
        self.state.extract_queue = ExtractionQueue(maxsize=DEFAULT_L2_PROJECTION_CLAIM_LIMIT)
        self.state.projection_wakeup.clear()
        self.state.reconcile_queue = EntityReviewQueue()
        self.state.snapshot_queue = EntityReviewQueue()
        self.state.entity_locks.clear()
        await self.state.session_entities.clear()
        self.state.entity_resolution_cache = {}
        self.state.stats = L2PipelineStats()
        self.state.projection_consumer = self.new_projection_consumer()

    def new_projection_consumer(self) -> ProjectionJobConsumer:
        return ProjectionJobConsumer(
            self.state.cognition_store.projection_jobs if self.state.cognition_store is not None else None,
            self.state.l1_store,
            ProjectionBatchBuilder(self.state.batch_flush_interval_seconds, self.queues.record_batch_flush),
            enqueue=self.queues.enqueue_extract_job,
            drain_links=self.links.drain_event_entity_link_outbox,
            claim_limit=DEFAULT_L2_PROJECTION_CLAIM_LIMIT,
            stale_queued_timeout=DEFAULT_L2_PROJECTION_STALE_QUEUED_TIMEOUT_SECONDS,
            stale_running_timeout=DEFAULT_L2_PROJECTION_STALE_RUNNING_TIMEOUT_SECONDS,
            heartbeat_interval_seconds=DEFAULT_L2_PROJECTION_HEARTBEAT_INTERVAL_SECONDS,
        )
