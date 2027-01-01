"""Orchestrate history import jobs and manage their lifecycle."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Any

from ...core.logger import get_logger
from ...core.operation_barrier import AsyncOperationBarrier
from ...plugins.history_importers import HistoryImporterRegistry, RegisteredHistoryImporter
from ..authorship import HistoryDocumentSpanKind, classify_history_document_spans
from ..event_contracts import AuthorType
from ..privacy_filter import should_exclude_event_from_llm
from .import_content import (
    _confirmation_payload,
    _validate_included_sources,
)
from .import_contracts import (
    HISTORY_IMPORT_SOURCE,
    MAX_MARKDOWN_FILE_BYTES,
    MAX_MARKDOWN_FILES,
    MAX_MARKDOWN_TOTAL_BYTES,
    SOURCE_PREVIEW_MAX_CHARS,
    SOURCE_PREVIEW_MAX_RECORDS,
    HistoryImportError,
    HistoryImportNotFoundError,
    HistoryImportValidationError,
)
from .import_previews import (
    HistoryImportPreviews,
)
from .import_processing import (
    HistoryImportProcessing,
)
from .markdown_parser import DOCUMENT_AUTHOR
from .models import (
    HistoryImportAppendResult,
    HistoryImportJob,
    HistoryImportSourcePreview,
)
from .store import HistoryImportStore

logger = get_logger(__name__)
RECENT_IMPORT_PREVIEW_LIMIT = 3


def _first_contact_excerpt(content: str) -> str | None:
    """Use one contiguous passage of complete authored lines for an opening."""
    for span in classify_history_document_spans(content):
        if span.kind is not HistoryDocumentSpanKind.AUTHOR_PROSE:
            continue
        text = content[span.start:span.end]
        if span.start and content[span.start - 1] != "\n":
            text = text.partition("\n")[2]
        if span.end < len(content) and not text.endswith("\n"):
            text = text.rpartition("\n")[0]
        passage = ""
        for line in text.splitlines():
            candidate = " ".join((passage, " ".join(line.split()))).strip()
            if len(candidate) > 320:
                break
            passage = candidate
        if passage:
            return passage.replace("<", "‹").replace(">", "›")
    return None


class HistoryImportService:
    """Coordinate job state, confirmation and cancellation across import operations."""

    def __init__(
        self,
        *,
        store: HistoryImportStore,
        memory: Any,
        importer_registry: HistoryImporterRegistry | None = None,
        connection_name_resolver: Callable[[str], str | None] | None = None,
        consolidation_request: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._store = store
        self._memory = memory
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._quick_tasks: dict[str, asyncio.Task[None]] = {}
        self._confirmation_payloads: dict[
            str,
            tuple[bool, tuple[str, ...] | None, tuple[str, ...]],
        ] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._deletion_lock = asyncio.Lock()
        self._operation_barrier = AsyncOperationBarrier()
        self.previews = HistoryImportPreviews(self, store, memory, importer_registry, connection_name_resolver)
        self.processing = HistoryImportProcessing(self, store, memory, consolidation_request)

    def list_importers(self) -> list[RegisteredHistoryImporter]:
        return self.previews.list_importers()

    def connection_display_name(self, connection_id: str) -> str | None:
        return self.previews.connection_display_name(connection_id)

    async def start(self) -> None:
        """Resume confirmed imports from their last durable boundary."""

        self.previews.start()
        async with self._operation():
            await self.processing.log_integrity_audit(checkpoint="startup")
            quick_resumable_job_ids = await self._store.list_quick_resumable_job_ids()
            resumable_job_ids = await self._store.list_resumable_job_ids()
            logger.info(
                "History import service started",
                process_id=os.getpid(),
                quick_resumable_job_count=len(quick_resumable_job_ids),
                resumable_job_count=len(resumable_job_ids),
            )
            for job_id in quick_resumable_job_ids:
                self._start_quick(job_id)
            for job_id in resumable_job_ids:
                self._start_background(job_id)

    async def stop(self) -> None:
        self.previews.stop_accepting()
        async with self._operation_barrier.exclusive():
            await self._cancel_background_tasks()
            await self.previews.drain_importer_parse_tasks()
            self._locks.clear()

    @asynccontextmanager
    async def user_content_clear_boundary(self) -> AsyncIterator[None]:
        """Seal import work and drain background tasks before durable deletion."""

        async with self._operation_barrier.exclusive():
            await self._cancel_background_tasks()
            self._locks.clear()
            yield

    async def preview_markdown_paths(self, paths: list[str], *, source_names: dict[str, str] | None = None) -> HistoryImportJob:
        return await self.previews.preview_markdown_paths(paths, source_names=source_names)

    async def append_markdown_paths(
        self,
        *,
        job_id: str,
        paths: list[str],
        source_names: dict[str, str] | None = None,
    ) -> HistoryImportAppendResult:
        return await self.previews.append_markdown_paths(
            job_id=job_id,
            paths=paths,
            source_names=source_names,
        )

    async def preview_importer_paths(
        self,
        *,
        plugin_id: str,
        importer_id: str,
        connection_id: str,
        paths: list[str],
        start_month: str | None = None,
        end_month: str | None = None,
    ) -> HistoryImportJob:
        return await self.previews.preview_importer_paths(
            plugin_id=plugin_id,
            importer_id=importer_id,
            connection_id=connection_id,
            paths=paths,
            start_month=start_month,
            end_month=end_month,
        )

    async def get_job(self, job_id: str) -> HistoryImportJob:
        """Return preview details only while the job still needs confirmation."""

        async with self._operation():
            job = await self._get_job_progress(job_id)
            if job.status == "preview_ready":
                return await self._get_job(job_id)
            return job

    async def _get_job(self, job_id: str) -> HistoryImportJob:
        """Load one job with participant, source, and content preview details."""

        job = await self._store.get_job(job_id)
        if job is None or job.deleted_at is not None or job.status == "deleted":
            raise HistoryImportNotFoundError()
        return job

    async def _get_job_progress(self, job_id: str, *, include_deleted: bool = False) -> HistoryImportJob:
        """Only cleanup and internal workers may inspect a deletion marker."""

        job = await self._store.get_job_progress(job_id)
        if job is None or (not include_deleted and (job.deleted_at is not None or job.status == "deleted")):
            raise HistoryImportNotFoundError()
        return job

    async def list_jobs(self, *, limit: int = 20) -> list[HistoryImportJob]:
        """Return active imports for reader-facing progress and deletion."""

        async with self._operation():
            return await self._store.list_active_jobs(limit=limit)

    async def recent_visible_events(self, job_id: str) -> list[dict[str, Any]]:
        """Preview only currently visible L1 records stored for this confirmed job."""
        async with self._operation(), self._deletion_lock:
            job = await self._get_job_progress(job_id)
            if not job.quick_ready or not self._scope_confirmed(job):
                return []
            # Allow for withdrawn records, without scanning an entire chat archive.
            candidates = await self._store.recent_stored_event_ids(
                job_id=job_id, limit=RECENT_IMPORT_PREVIEW_LIMIT * 3,
            )
            visible: list[dict[str, Any]] = []
            for event_id in candidates:
                event = await self._visible_import_event(event_id)
                if event:
                    visible.append(event)
                    if len(visible) == RECENT_IMPORT_PREVIEW_LIMIT:
                        break
            return visible

    async def _visible_import_event(self, event_id: str) -> dict[str, Any] | None:
        event = await self._memory.l1.get_user_visible_event(event_id)
        if not event or event.get("event_id") != event_id or event.get("source") != HISTORY_IMPORT_SOURCE:
            return None
        content = event.get("content")
        return event if isinstance(content, str) and content.strip() else None

    async def get_source_preview(
        self,
        *,
        job_id: str,
        source_id: str,
    ) -> HistoryImportSourcePreview:
        return await self.previews.get_source_preview(job_id=job_id, source_id=source_id)

    async def update_selection(
        self,
        *,
        job_id: str,
        included_source_ids: list[str],
    ) -> HistoryImportJob:
        """Persist the file subset selected in the preview."""

        async with self._operation():
            return await self._update_selection(
                job_id=job_id,
                included_source_ids=included_source_ids,
            )

    async def _update_selection(
        self,
        *,
        job_id: str,
        included_source_ids: list[str],
    ) -> HistoryImportJob:
        """Update selection while the service operation boundary is held."""

        lock = self._lock_for(job_id)
        async with lock:
            job = await self._get_job(job_id)
            if self._scope_confirmed(job) or job.quick_ready or job.imported_count > 0:
                raise HistoryImportValidationError("history_import_selection_locked")
            normalized = _validate_included_sources(
                job,
                included_source_ids,
                allow_empty=True,
            )
            try:
                return await self._store.update_selection(
                    job_id=job_id,
                    included_source_ids=normalized,
                )
            except ValueError as exc:
                if str(exc) == "history_import_selection_locked":
                    raise HistoryImportValidationError(str(exc)) from exc
                raise
            except KeyError as exc:
                raise HistoryImportNotFoundError() from exc

    async def confirm(
        self,
        *,
        job_id: str,
        confirm_personal_writing: bool,
        included_source_ids: list[str] | None = None,
        self_participant_ids: list[str] | None = None,
    ) -> HistoryImportJob:
        """Confirm authorship, prepare recent raw context, and continue in order."""

        task = self._start_confirmation(
            job_id=job_id,
            confirm_personal_writing=confirm_personal_writing,
            included_source_ids=included_source_ids,
            self_participant_ids=self_participant_ids,
        )
        await asyncio.shield(task)
        return await self.get_job(job_id)

    async def _confirm(
        self,
        *,
        job_id: str,
        confirm_personal_writing: bool,
        included_source_ids: list[str] | None = None,
        self_participant_ids: list[str] | None = None,
    ) -> HistoryImportJob:
        """Persist one confirmed scope while the operation boundary is held."""

        lock = self._lock_for(job_id)
        async with lock:
            job = await self._get_job(job_id)
            selected_files = _validate_included_sources(
                job,
                included_source_ids if included_source_ids is not None else job.included_source_ids,
            )
            participants = await self._store.list_participants_for_sources(
                job_id=job_id,
                included_source_ids=selected_files,
            )
            participant_ids = {item.participant_id for item in participants}
            selected_source_set = set(selected_files)
            selected_kinds = {
                source.detected_kind
                for source in job.sources
                if source.source_id in selected_source_set
            }
            if selected_kinds == {"document"}:
                if DOCUMENT_AUTHOR not in participant_ids:
                    raise HistoryImportValidationError("history_import_unsupported_source_kind")
                if not confirm_personal_writing:
                    raise HistoryImportValidationError("personal_writing_confirmation_required")
                selected = [DOCUMENT_AUTHOR]
            elif selected_kinds == {"chat"}:
                selected = list(dict.fromkeys(self_participant_ids or []))
                if not selected or any(item not in participant_ids for item in selected):
                    raise HistoryImportValidationError("history_import_self_participant_required")
            else:
                raise HistoryImportValidationError("history_import_unsupported_source_kind")
            logger.info(
                "History import confirmation started",
                process_id=os.getpid(),
                job_id=job_id,
                selected_file_count=len(selected_files),
                total_record_count=job.total_records,
                imported_count=job.imported_count,
                quick_ready=job.quick_ready,
            )
            try:
                await self._store.set_scope(
                    job_id=job_id,
                    self_participant_ids=selected,
                    included_source_ids=selected_files,
                )
            except ValueError as exc:
                reason = str(exc)
                if reason == "history_import_non_append_update":
                    raise HistoryImportValidationError(
                        "history_importer_non_append_update"
                    ) from exc
                if reason in {
                    "history_import_scope_conflict",
                    "history_import_speaker_role_conflict",
                }:
                    raise HistoryImportValidationError(reason) from exc
                raise
            except KeyError as exc:
                raise HistoryImportNotFoundError() from exc
            return await self._get_job_progress(job_id)

    async def get_first_contact_snippet(self, *, is_local_provider: bool = False) -> str | None:
        """Use only visible, shareable user writing from the latest confirmed import."""
        async with self._operation(), self._deletion_lock:
            candidates = await self._store.list_first_contact_candidates(limit=16)
            selected: list[str] = []
            additional: list[str] = []
            seen_sources: set[str] = set()
            for source_id, event_id in candidates:
                event = await self._visible_import_event(event_id)
                if not event or event.get("author_type") != AuthorType.USER.label:
                    continue
                if should_exclude_event_from_llm(event, is_local_provider=is_local_provider):
                    continue
                excerpt = await asyncio.to_thread(_first_contact_excerpt, event["content"])
                if not excerpt:
                    continue
                line = f"- {excerpt}"
                if source_id in seen_sources:
                    additional.append(line)
                    continue
                seen_sources.add(source_id)
                selected.append(line)
                if len(selected) >= 4:
                    break
            return "\n".join((selected + additional)[:4]) or None

    async def resume(self, job_id: str) -> HistoryImportJob:
        async with self._operation():
            return await self._resume(job_id)

    async def _resume(self, job_id: str) -> HistoryImportJob:
        async with self._lock_for(job_id):
            job = await self._get_job_progress(job_id)
            if not job.quick_ready:
                if not self._scope_confirmed(job):
                    raise HistoryImportValidationError("history_import_not_confirmed")
                await self._store.mark_running(job_id=job_id)
                self._start_quick(job_id)
                return await self._get_job_progress(job_id)
            reset_count = await self._store.reset_skipped_projections(job_id=job_id)
            if job.status == "completed" and reset_count == 0:
                return job
            await self._store.mark_running(job_id=job_id)
            self._start_background(job_id)
            return await self._get_job_progress(job_id)

    async def discard_preview(self, job_id: str) -> None:
        """Discard only an unconfirmed draft, even when another device just confirmed it."""
        async with self._operation(), self._deletion_lock, self._lock_for(job_id):
            job = await self._get_job_progress(job_id, include_deleted=True)
            if job.status == "deleted":
                return
            if job.status != "preview_ready" or self._scope_confirmed(job) or job.imported_count:
                raise HistoryImportValidationError("history_import_selection_locked")
            await self._store.mark_deleted(job_id=job_id)

    async def delete(self, job_id: str) -> None:
        async with self._operation():
            await self._delete(job_id)

    async def _delete(self, job_id: str) -> None:
        tasks = [
            task
            for task in (
                self._quick_tasks.pop(job_id, None),
                self._tasks.pop(job_id, None),
            )
            if task is not None
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        async with self._deletion_lock:
            async with self._lock_for(job_id):
                job = await self._get_job_progress(job_id, include_deleted=True)
                if job.status == "deleted":
                    return
                event_ids = await self._store.list_unreferenced_event_ids_for_delete(job_id=job_id)
                logger.info(
                    "History import deletion started",
                    process_id=os.getpid(),
                    job_id=job_id,
                    unreferenced_event_count=len(event_ids),
                )
                with self.processing.track_event_changes():
                    if event_ids:
                        await self._memory.forget_reimportable_source_events(
                            event_ids,
                            reason="history_import_deleted",
                        )
                    await self._store.mark_deleted(job_id=job_id)
                await self.processing.log_integrity_audit(checkpoint="deleted")

    def _start_confirmation(
        self,
        *,
        job_id: str,
        confirm_personal_writing: bool,
        included_source_ids: list[str] | None,
        self_participant_ids: list[str] | None,
    ) -> asyncio.Task[None]:
        request_payload = _confirmation_payload(
            confirm_personal_writing=confirm_personal_writing,
            included_source_ids=included_source_ids,
            self_participant_ids=self_participant_ids,
        )
        existing = self._quick_tasks.get(job_id)
        if existing is not None and not existing.done():
            if self._confirmation_payloads.get(job_id) != request_payload:
                raise HistoryImportValidationError("history_import_confirmation_conflict")
            return existing
        task = asyncio.create_task(
            self._confirm_and_run_quick(
                job_id=job_id,
                confirm_personal_writing=confirm_personal_writing,
                included_source_ids=included_source_ids,
                self_participant_ids=self_participant_ids,
            ),
            name=f"history-import-confirm:{job_id}",
        )
        self._quick_tasks[job_id] = task
        self._confirmation_payloads[job_id] = request_payload
        task.add_done_callback(partial(self._quick_task_finished, job_id))
        return task

    async def _confirm_and_run_quick(
        self,
        *,
        job_id: str,
        confirm_personal_writing: bool,
        included_source_ids: list[str] | None,
        self_participant_ids: list[str] | None,
    ) -> None:
        async with self._operation():
            await self._confirm(
                job_id=job_id,
                confirm_personal_writing=confirm_personal_writing,
                included_source_ids=included_source_ids,
                self_participant_ids=self_participant_ids,
            )
        await self.processing.run_quick(job_id)

    def _start_quick(self, job_id: str) -> asyncio.Task[None]:
        existing = self._quick_tasks.get(job_id)
        if existing is not None and not existing.done():
            return existing
        task = asyncio.create_task(
            self.processing.run_quick(job_id),
            name=f"history-import-quick:{job_id}",
        )
        self._quick_tasks[job_id] = task
        task.add_done_callback(partial(self._quick_task_finished, job_id))
        return task

    def _quick_task_finished(
        self,
        job_id: str,
        task: asyncio.Task[None],
    ) -> None:
        if self._quick_tasks.get(job_id) is task:
            self._quick_tasks.pop(job_id, None)
            self._confirmation_payloads.pop(job_id, None)
        if task.cancelled():
            return
        task.exception()

    def _start_background(self, job_id: str) -> None:
        existing = self._tasks.get(job_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(
            self.processing.run_background(job_id),
            name=f"history-import:{job_id}",
        )
        self._tasks[job_id] = task
        task.add_done_callback(partial(self._task_finished, job_id))

    def _task_finished(self, job_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(job_id) is task:
            self._tasks.pop(job_id, None)

    def _lock_for(self, job_id: str) -> asyncio.Lock:
        return self._locks.setdefault(job_id, asyncio.Lock())

    @staticmethod
    def _scope_confirmed(job: HistoryImportJob) -> bool:
        return bool(job.included_source_ids and job.self_participant_ids)

    @asynccontextmanager
    async def _operation(self) -> AsyncIterator[None]:
        """Keep clear-lock ordering stable across API and background entry points."""

        async with self._memory.memory_operation_guard():
            async with self._operation_barrier.operation():
                yield

    async def _cancel_background_tasks(self) -> None:
        tasks = [*self._quick_tasks.values(), *self._tasks.values()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._quick_tasks.clear()
        self._tasks.clear()
        self._confirmation_payloads.clear()


__all__ = [
    "HistoryImportError",
    "HistoryImportNotFoundError",
    "HistoryImportService",
    "HistoryImportValidationError",
    "MAX_MARKDOWN_FILES",
    "MAX_MARKDOWN_FILE_BYTES",
    "MAX_MARKDOWN_TOTAL_BYTES",
    "SOURCE_PREVIEW_MAX_CHARS",
    "SOURCE_PREVIEW_MAX_RECORDS",
]
