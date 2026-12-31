"""Persist source records and hand off history-import jobs to memory."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from ...core.logger import get_logger
from .import_content import (
    _memory_event_for_record,
)
from .import_contracts import (
    HISTORY_IMPORT_SOURCE,
    PROJECTION_BATCH_SIZE,
    RAW_BATCH_SIZE,
    HistoryImportValidationError,
    _HistoryImportEpochChanged,
)
from .models import (
    HistoryImportJob,
    HistoryImportRecord,
)
from .store import HistoryImportStore

if TYPE_CHECKING:
    from .service import HistoryImportService


logger = get_logger(__name__)


class HistoryImportProcessing:
    """Persist source records and hand off history-import jobs to memory."""

    def __init__(
        self, jobs: HistoryImportService, store: HistoryImportStore, memory: Any,
        consolidation_request: Callable[[], Awaitable[None]] | None,
    ) -> None:
        self.jobs = jobs
        self._store = store
        self._memory = memory
        self._consolidation_request = consolidation_request
        self._event_writers = 0
        self._event_revision = 0

    @contextmanager
    def track_event_changes(self) -> Iterator[None]:
        """Invalidate overlapping audits without locking writes during a full ledger scan."""
        self._event_writers += 1
        try:
            yield
        finally:
            self._event_writers -= 1
            self._event_revision += 1

    async def run_quick(self, job_id: str) -> None:
        """Idempotently finish the quick L1 boundary for one confirmed scope."""

        try:
            async with self.jobs._operation():
                async with self.jobs._lock_for(job_id):
                    job = await self.jobs._get_job_progress(job_id, include_deleted=True)
                    if job.status == "deleted":
                        return
                    if job.quick_ready:
                        self.jobs._start_background(job_id)
                        return
                    if not self.jobs._scope_confirmed(job):
                        raise HistoryImportValidationError("history_import_not_confirmed")
                    await self._store.mark_running(job_id=job_id)
                    expected_epoch = self._memory.memory_operation_epoch()
                    quick_records = await self._store.select_quick_records(job_id=job_id)
            # Individual documents may be several MiB; chat rows share a bounded write.
            batch_size = RAW_BATCH_SIZE if job.source_type == "platform_chat" else 1
            for offset in range(0, len(quick_records), batch_size):
                async with self.jobs._operation(), self.jobs._lock_for(job_id):
                    await self._store_raw_batch(
                        quick_records[offset:offset + batch_size], quick=True, expected_epoch=expected_epoch,
                    )
                await asyncio.sleep(0)
            async with self.jobs._operation():
                async with self.jobs._lock_for(job_id):
                    if self._memory.memory_operation_epoch() != expected_epoch:
                        raise _HistoryImportEpochChanged
                    await self._store.mark_quick_ready(job_id=job_id)
                    quick_ready_job = await self.jobs._get_job_progress(job_id)
                    await self._log_job_checkpoint(
                        checkpoint="quick_ready",
                        job=quick_ready_job,
                    )
                    await self.log_integrity_audit(checkpoint="quick_ready")
            self.jobs._start_background(job_id)
        except asyncio.CancelledError:
            logger.info(
                "History import quick task cancelled",
                process_id=os.getpid(),
                job_id=job_id,
            )
            raise
        except _HistoryImportEpochChanged as exc:
            reason = await self._pause_after_memory_change(job_id)
            raise HistoryImportValidationError(reason) from exc
        except HistoryImportValidationError:
            raise
        except Exception as exc:
            logger.exception(
                "History import quick task failed",
                job_id=job_id,
                error_type=type(exc).__name__,
            )
            async with self.jobs._operation():
                async with self.jobs._lock_for(job_id):
                    await self._store.mark_failed(
                        job_id=job_id,
                        error_text=type(exc).__name__,
                    )

    async def run_background(self, job_id: str) -> None:
        try:
            async with self.jobs._operation():
                async with self.jobs._lock_for(job_id):
                    expected_epoch = self._memory.memory_operation_epoch()
                    await self._store.mark_running(job_id=job_id)
                    running_job = await self.jobs._get_job_progress(job_id)
                    await self._log_job_checkpoint(
                        checkpoint="background_started",
                        job=running_job,
                    )
            await self._run_stage(running_job, projection=False, expected_epoch=expected_epoch)
            while True:
                await self._run_stage(running_job, projection=True, expected_epoch=expected_epoch)
                async with self.jobs._operation(), self.jobs._lock_for(job_id):
                    if self._memory.memory_operation_epoch() != expected_epoch:
                        raise _HistoryImportEpochChanged
                    # A concurrent explicit retry can reopen earlier skipped rows
                    # while this job still owns its background task.
                    if await self._store.has_pending_projection(job_id=job_id):
                        continue
                    await self._store.mark_completed(job_id=job_id)
                    completed_job = await self.jobs._get_job_progress(job_id)
                    await self._log_job_checkpoint(
                        checkpoint="completed",
                        job=completed_job,
                    )
                    await self.log_integrity_audit(checkpoint="completed")
                    break
            if self._consolidation_request is not None:
                try:
                    await self._consolidation_request()
                except Exception:
                    logger.exception("History import consolidation request failed")
        except asyncio.CancelledError:
            logger.info(
                "History import background task cancelled",
                process_id=os.getpid(),
                job_id=job_id,
            )
            raise
        except _HistoryImportEpochChanged:
            await self._pause_after_memory_change(job_id)
        except Exception as exc:
            logger.exception(
                "History import failed",
                job_id=job_id,
                error=repr(exc),
            )
            async with self.jobs._operation():
                async with self.jobs._lock_for(job_id):
                    await self._store.mark_failed(
                        job_id=job_id,
                        error_text=type(exc).__name__,
                    )

    async def _pause_after_memory_change(self, job_id: str) -> str:
        """A single forgotten event can advance the epoch without deleting this job."""
        async with self.jobs._operation(), self.jobs._lock_for(job_id):
            job = await self._store.get_job_progress(job_id)
            if job is None or job.deleted_at is not None or job.status == "deleted":
                return "memory_cleared_during_import"
            reason = "memory_changed_during_import"
            await self._store.mark_failed(job_id=job_id, error_text=reason)
            logger.warning(
                "History import paused because the memory epoch changed",
                process_id=os.getpid(),
                job_id=job_id,
            )
            return reason

    async def _run_stage(
        self, job: HistoryImportJob, *, projection: bool, expected_epoch: int,
    ) -> None:
        job_id = job.job_id
        async with self.jobs._operation(), self.jobs._lock_for(job_id):
            keys = await self._store.pending_record_keys(job=job, projection=projection)
        batch_size = PROJECTION_BATCH_SIZE if projection else RAW_BATCH_SIZE
        for offset in range(0, len(keys), batch_size):
            page = keys[offset:offset + batch_size]
            async with self.jobs._operation(), self.jobs._lock_for(job_id):
                if self._memory.memory_operation_epoch() != expected_epoch:
                    raise _HistoryImportEpochChanged
                if projection:
                    records = await self._store.list_pending_projection_records(job_id=job_id, keys=page)
                    outcomes = {}
                    for record in records:
                        outcomes[record.job_record_id] = await self._project_record(
                            record, expected_epoch=expected_epoch,
                        )
                    await self._store.acknowledge_batch(job_id=job_id, outcomes=outcomes, projection=True)
                else:
                    records = await self._store.list_pending_raw_records(job_id=job_id, keys=page)
                    if records:
                        await self._store_raw_batch(records, quick=False, expected_epoch=expected_epoch)
                if offset % (batch_size * 10) == 0 or offset + batch_size >= len(keys):
                    await self._log_job_checkpoint(
                        checkpoint="projection_batch_completed" if projection else "raw_batch_completed",
                        job=await self.jobs._get_job_progress(job_id),
                        batch_record_count=len(records),
                    )
            await asyncio.sleep(0)

    async def _store_raw_batch(
        self, records: list[HistoryImportRecord], *, quick: bool, expected_epoch: int,
    ) -> None:
        events = [_memory_event_for_record(record) for record in records]
        async with self._memory.governed_l1_write_guard():
            if self._memory.memory_operation_epoch() != expected_epoch:
                raise _HistoryImportEpochChanged
            with self.track_event_changes():
                if len(events) == 1:
                    stored = [await self._memory.store_governed_l1_event_under_write_lock(events[0])]
                else:
                    stored = await self._memory.store_governed_l1_events_under_write_lock(events)
                outcomes = {
                    record.job_record_id: event_id is not None
                    for record, event_id in zip(records, stored, strict=True)
                }
                await self._store.acknowledge_batch(
                    job_id=records[0].job_id, outcomes=outcomes, projection=False, quick=quick,
                )
        if not all(outcomes.values()):
            logger.warning(
                "History import raw events were skipped",
                process_id=os.getpid(),
                job_id=records[0].job_id,
                skipped_count=sum(not accepted for accepted in outcomes.values()),
                quick=quick,
            )

    async def _project_record(
        self,
        record: HistoryImportRecord,
        *,
        expected_epoch: int,
    ) -> bool:
        result = await self._memory.ingest_event(
            _memory_event_for_record(record),
            expected_epoch=expected_epoch,
        )
        if result.get("skip_reason") == "memory_clear_epoch_changed":
            raise _HistoryImportEpochChanged
        event_id = str(result.get("event_id") or record.event_id)
        handed_off = bool(result.get("l2_job_enqueued"))
        governed_skip = bool(
            result.get("skipped") or result.get("skipped_derivations") or result.get("skip_reason")
        )
        if not handed_off and not governed_skip:
            l2_store = getattr(self._memory, "l2", None)
            has_projection_job = getattr(l2_store, "has_projection_job", None)
            if callable(has_projection_job):
                try:
                    handed_off = bool(await has_projection_job(event_id=event_id))
                except Exception as exc:
                    logger.warning(
                        "History import could not verify an existing L2 projection job",
                        process_id=os.getpid(),
                        job_id=record.job_id,
                        job_record_id=record.job_record_id,
                        event_id=event_id,
                        error=type(exc).__name__,
                    )
        if governed_skip or not handed_off:
            logger.warning(
                "History import projection was skipped",
                process_id=os.getpid(),
                job_id=record.job_id,
                job_record_id=record.job_record_id,
                event_id=event_id,
                skip_reason=result.get("skip_reason"),
            )
            return False
        return True

    async def _log_job_checkpoint(
        self,
        *,
        checkpoint: str,
        job: HistoryImportJob,
        batch_record_count: int | None = None,
    ) -> None:
        """Log progress counters without recording imported names or content."""

        l1_event_count = await self._l1_history_event_count() if batch_record_count is None else None
        logger.info(
            "History import checkpoint",
            process_id=os.getpid(),
            checkpoint=checkpoint,
            job_id=job.job_id,
            status=job.status,
            total_record_count=job.total_records,
            quick_imported_count=job.quick_imported_count,
            imported_count=job.imported_count,
            projected_count=job.projected_count,
            quick_ready=job.quick_ready,
            batch_record_count=batch_record_count,
            l1_history_event_count=l1_event_count,
        )

    async def log_integrity_audit(self, *, checkpoint: str) -> None:
        """Compare the import ledger with active L1 rows without logging content."""

        try:
            jobs = await self._store.list_active_jobs(limit=100)
            revision = self._event_revision
            ledger_imported_count = await self._store.count_active_imported_events()
            l1_event_count = await self._l1_history_event_count()
            concurrent_change = self._event_writers > 0 or self._event_revision != revision
            audit_truncated = len(jobs) == 100
            consistent = None if concurrent_change or l1_event_count is None else ledger_imported_count == l1_event_count
            log = logger.warning if consistent is False else logger.info
            log(
                "History import integrity audit",
                process_id=os.getpid(),
                checkpoint=checkpoint,
                active_job_count=len(jobs),
                completed_job_count=sum(1 for job in jobs if job.status == "completed"),
                ledger_imported_count=ledger_imported_count,
                l1_history_event_count=l1_event_count,
                concurrent_change=concurrent_change,
                consistent=consistent,
                audit_truncated=audit_truncated,
            )
        except Exception as exc:
            logger.warning(
                "History import integrity audit unavailable",
                process_id=os.getpid(),
                checkpoint=checkpoint,
                error_type=type(exc).__name__,
            )

    async def _l1_history_event_count(self) -> int | None:
        l1 = getattr(self._memory, "l1", None)
        counter = getattr(l1, "count_events", None)
        if not callable(counter):
            return None
        try:
            return int(await counter(source_filters=[HISTORY_IMPORT_SOURCE]))
        except Exception as exc:
            logger.warning(
                "History import L1 count unavailable",
                process_id=os.getpid(),
                error_type=type(exc).__name__,
            )
            return None
