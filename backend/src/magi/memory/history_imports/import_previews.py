"""Read and validate user-selected history import previews."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.history_imports import HistoryImportEmptyError, HistoryImportLimitError
from pydantic import ValidationError

from ...core.logger import get_logger
from ...plugins.history_importers import HistoryImporterRegistry, RegisteredHistoryImporter
from ...utils.calendar_timezone import local_calendar_timezone_id
from .import_content import (
    _build_records,
    _is_meaningful_imported_message,
    _parse_markdown_selection,
    _platform_import_fingerprint,
    _platform_participant_id,
)
from .import_contracts import (
    IMPORTER_PARSE_SHUTDOWN_GRACE_SECONDS,
    IMPORTER_PARSE_TIMEOUT_SECONDS,
    MAX_CONCURRENT_IMPORTER_PARSERS,
    MAX_MARKDOWN_FILES,
    QUICK_MAX_RECORDS,
    QUICK_TARGET_RECORDS,
    SOURCE_PREVIEW_MAX_CHARS,
    SOURCE_PREVIEW_MAX_RECORDS,
    HistoryImportNotFoundError,
    HistoryImportValidationError,
    _HistoryImporterOutputInvalid,
    _HistoryImporterOutputTooLarge,
)
from .import_validation import (
    _bounded_import_warnings,
    _run_history_importer_in_worker,
    _validate_importer_paths,
    _validate_month_range,
    _validation_error_is_size_limit,
)
from .models import (
    HistoryImportAppendResult,
    HistoryImportJob,
    HistoryImportRecord,
    HistoryImportSourcePreview,
    ParsedHistorySource,
)
from .store import HistoryImportStore

if TYPE_CHECKING:
    from .service import HistoryImportService


logger = get_logger(__name__)


class HistoryImportPreviews:
    """Read and validate user-selected history import previews."""

    def __init__(
        self, jobs: HistoryImportService, store: HistoryImportStore, memory: Any,
        importer_registry: HistoryImporterRegistry | None,
        connection_name_resolver: Callable[[str], str | None] | None,
    ) -> None:
        self.jobs = jobs
        self._store = store
        self._memory = memory
        self._importer_registry = importer_registry or HistoryImporterRegistry()
        self._connection_name_resolver = connection_name_resolver
        self._importer_parse_slots = asyncio.BoundedSemaphore(MAX_CONCURRENT_IMPORTER_PARSERS)
        self._importer_parse_tasks: set[asyncio.Task[Any]] = set()
        self._importer_lifecycle_generation = 0
        self._accepting_importer_previews = True

    def list_importers(self) -> list[RegisteredHistoryImporter]:
        """Return enabled importer contributions available to the host UI."""

        return [entry for entry in self._importer_registry.list() if entry.connection_id is not None]

    def connection_display_name(self, connection_id: str) -> str | None:
        """Return the host-owned account label for an enabled importer."""
        return self._connection_name_resolver(connection_id) if self._connection_name_resolver else None

    def start(self) -> None:
        self._accepting_importer_previews = True

    def stop_accepting(self) -> None:
        self._accepting_importer_previews = False
        self._importer_lifecycle_generation += 1

    async def preview_markdown_paths(self, paths: list[str], *, source_names: dict[str, str] | None = None) -> HistoryImportJob:
        """Parse selected files or folders and persist a safe preview."""

        async with self.jobs._operation():
            return await self._preview_markdown_paths(paths, source_names=source_names)

    async def _preview_markdown_paths(self, paths: list[str], *, source_names: dict[str, str] | None = None) -> HistoryImportJob:
        """Persist one preview while the service operation boundary is held."""

        parsed_files, file_fingerprints, fingerprint, warnings = await asyncio.to_thread(_parse_markdown_selection, paths, source_names)
        existing = await self._store.find_active_by_fingerprint(fingerprint)
        if existing is not None:
            return existing

        now = time.time()
        job_id = f"him_{uuid.uuid4().hex}"
        detected_kinds = {item.detected_kind for item in parsed_files}
        detected_kind = next(iter(detected_kinds)) if len(detected_kinds) == 1 else "mixed"
        records = _build_records(
            job_id=job_id,
            file_fingerprints=file_fingerprints,
            parsed_files=parsed_files,
            now=now,
        )
        job = HistoryImportJob(
            job_id=job_id,
            source_type="markdown",
            source_fingerprint=fingerprint,
            source_ids=[item.source_id for item in parsed_files],
            included_source_ids=[item.source_id for item in parsed_files],
            detected_kind=detected_kind,
            status="preview_ready",
            total_records=len(records),
            meaningful_records=sum(1 for record in records if record.meaningful),
            quick_target_records=QUICK_TARGET_RECORDS,
            quick_max_records=QUICK_MAX_RECORDS,
            quick_imported_count=0,
            imported_count=0,
            projected_count=0,
            projection_target_count=0,
            self_participant_ids=[],
            warnings=warnings,
            quick_ready=False,
            created_at=now,
            updated_at=now,
        )
        return await self._store.create_preview(job=job, records=records)

    async def append_markdown_paths(
        self,
        *,
        job_id: str,
        paths: list[str],
        source_names: dict[str, str] | None = None,
    ) -> HistoryImportAppendResult:
        """Extend an unconfirmed Markdown preview without replacing its selection."""

        async with self.jobs._operation():
            lock = self.jobs._lock_for(job_id)
            async with lock:
                job = await self.jobs._get_job(job_id)
                if job.source_type != "markdown":
                    raise HistoryImportValidationError("history_import_append_type_mismatch")
                if self.jobs._scope_confirmed(job) or job.quick_ready or job.imported_count > 0:
                    raise HistoryImportValidationError("history_import_selection_locked")
                parsed_files, file_fingerprints, _fingerprint, warnings = await asyncio.to_thread(
                    _parse_markdown_selection, paths, source_names
                )
                incoming_source_ids = {source.source_id for source in parsed_files}
                if len(set(job.source_ids).union(incoming_source_ids)) > MAX_MARKDOWN_FILES:
                    raise HistoryImportValidationError("markdown_too_many_files")
                now = time.time()
                records = _build_records(
                    job_id=job_id,
                    file_fingerprints=file_fingerprints,
                    parsed_files=parsed_files,
                    now=now,
                )
                try:
                    return await self._store.append_preview(
                        job_id=job_id,
                        records=records,
                        warnings=_bounded_import_warnings([*job.warnings, *warnings]),
                        allow_existing_source_updates=False,
                    )
                except KeyError as exc:
                    raise HistoryImportNotFoundError() from exc
                except ValueError as exc:
                    reason = str(exc)
                    if reason in {
                        "history_import_selection_locked",
                        "history_import_source_name_conflict",
                    }:
                        raise HistoryImportValidationError(reason) from exc
                    if reason == "history_import_source_identity_conflict":
                        raise HistoryImportValidationError(
                            "history_import_selection_changed"
                        ) from exc
                    raise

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
        """Parse a declared platform export and persist a host-owned preview."""

        if not self._accepting_importer_previews:
            raise HistoryImportValidationError("history_importer_not_available")
        lifecycle_generation = self._importer_lifecycle_generation
        if not connection_id or not connection_id.strip():
            raise HistoryImportValidationError("history_importer_not_available")
        registered = self._importer_registry.get(plugin_id, importer_id, connection_id=connection_id)
        if registered is None:
            raise HistoryImportValidationError("history_importer_not_available")
        _validate_month_range(registered, start_month, end_month)
        resolved_paths = _validate_importer_paths(paths, registered)
        expected_epoch = int(self._memory.memory_operation_epoch())
        try:
            initial_fingerprint = await asyncio.to_thread(
                _platform_import_fingerprint,
                registered,
                resolved_paths,
                start_month,
                end_month,
            )
            parsed = await asyncio.wait_for(
                self._invoke_history_importer(
                    registered,
                    resolved_paths,
                    lifecycle_generation=lifecycle_generation,
                    start_month=start_month,
                    end_month=end_month,
                ),
                timeout=IMPORTER_PARSE_TIMEOUT_SECONDS,
            )
            final_fingerprint = await asyncio.to_thread(
                _platform_import_fingerprint,
                registered,
                resolved_paths,
                start_month,
                end_month,
            )
        except HistoryImportLimitError as exc:
            raise HistoryImportValidationError("history_importer_output_too_large") from exc
        except HistoryImportEmptyError as exc:
            raise HistoryImportValidationError("history_importer_no_sources") from exc
        except TimeoutError as exc:
            logger.warning(
                "History importer parse timed out",
                plugin_id=plugin_id,
                importer_id=importer_id,
            )
            raise HistoryImportValidationError("history_importer_timeout") from exc
        except (ValidationError, _HistoryImporterOutputInvalid) as exc:
            logger.warning(
                "History importer returned invalid output",
                plugin_id=plugin_id,
                importer_id=importer_id,
                error_type=type(exc).__name__,
            )
            reason = "history_importer_invalid_output"
            if isinstance(exc, _HistoryImporterOutputTooLarge) or (
                isinstance(exc, ValidationError) and _validation_error_is_size_limit(exc)
            ):
                reason = "history_importer_output_too_large"
            raise HistoryImportValidationError(reason) from exc
        except OSError as exc:
            logger.warning(
                "History importer selection changed during preview",
                plugin_id=plugin_id,
                importer_id=importer_id,
                error_type=type(exc).__name__,
            )
            raise HistoryImportValidationError("history_import_selection_changed") from exc
        except HistoryImportValidationError:
            raise
        except Exception as exc:
            logger.warning(
                "History importer parse failed",
                plugin_id=plugin_id,
                importer_id=importer_id,
                error_type=type(exc).__name__,
            )
            raise HistoryImportValidationError("history_importer_parse_failed") from exc
        if final_fingerprint != initial_fingerprint:
            raise HistoryImportValidationError("history_import_selection_changed")

        async with self.jobs._operation():
            if (
                not self._accepting_importer_previews
                or lifecycle_generation != self._importer_lifecycle_generation
            ):
                raise HistoryImportValidationError("history_importer_not_available")
            current = self._importer_registry.get(plugin_id, importer_id, connection_id=connection_id)
            if current is not registered:
                raise HistoryImportValidationError("history_importer_not_available")
            if int(self._memory.memory_operation_epoch()) != expected_epoch:
                raise HistoryImportValidationError("memory_cleared_during_import")
            timezone_id = local_calendar_timezone_id()
            if timezone_id is None:
                raise HistoryImportValidationError("history_import_timezone_unavailable")
            parsed_sources = [
                ParsedHistorySource(
                    source_id=source.source_id,
                    source_name=source.source_name,
                    session_key=source.session_key,
                    detected_kind=source.detected_kind,
                    records=[
                        {
                            "message_key": record.message_key,
                            "parent_message_key": record.parent_message_key,
                            "speaker_id": _platform_participant_id(
                                registered=registered,
                                source_id=source.source_id,
                                raw_speaker_id=record.speaker_id,
                            ),
                            "speaker_name": record.speaker_name,
                            "source_role": record.role_hint,
                            "content": record.content,
                            "event_at": record.occurred_at,
                            "timestamp_confidence": record.timestamp_confidence,
                            "timestamp_anchor_source": (
                                "source_timestamp"
                                if record.occurred_at is not None
                                else "source_order"
                            ),
                            "calendar_timezone_id": timezone_id,
                            "meaningful": _is_meaningful_imported_message(record.content),
                            "source_order": record.source_order,
                        }
                        for record in source.records
                    ],
                    warnings=list(source.warnings),
                )
                for source in parsed.sources
            ]
            try:
                await self._store.validate_platform_session_prefixes(
                    connection_id=connection_id,
                    importer_plugin_id=plugin_id,
                    importer_id=importer_id,
                    importer_format_version=registered.spec.format_version,
                    sources=parsed_sources,
                )
            except ValueError as exc:
                if str(exc) != "history_import_non_append_update":
                    raise
                raise HistoryImportValidationError("history_importer_non_append_update") from exc
            return await self._create_importer_preview(
                registered=registered,
                fingerprint=initial_fingerprint,
                parsed_sources=parsed_sources,
                warnings=list(parsed.warnings),
            )

    async def _create_importer_preview(
        self,
        *,
        registered: RegisteredHistoryImporter,
        fingerprint: str,
        parsed_sources: list[ParsedHistorySource],
        warnings: list[str],
    ) -> HistoryImportJob:
        if not parsed_sources:
            raise HistoryImportValidationError("history_importer_no_sources")
        source_ids = [source.source_id for source in parsed_sources]
        if len(source_ids) != len(set(source_ids)):
            raise HistoryImportValidationError("history_importer_duplicate_source_id")
        existing = await self._store.find_active_by_fingerprint(fingerprint)
        if existing is not None:
            return existing
        now = time.time()
        job_id = f"him_{uuid.uuid4().hex}"
        records = _build_records(
            job_id=job_id,
            file_fingerprints={},
            parsed_files=parsed_sources,
            now=now,
            importer_identity=(
                registered.connection_id,
                registered.plugin_id,
                registered.importer_id,
                registered.spec.format_version,
            ),
            missing_timestamp_anchor=0.0,
        )
        job = HistoryImportJob(
            job_id=job_id,
            source_type="platform_chat",
            source_fingerprint=fingerprint,
            source_ids=source_ids,
            included_source_ids=source_ids,
            detected_kind="chat",
            status="preview_ready",
            total_records=len(records),
            meaningful_records=sum(record.meaningful for record in records),
            quick_target_records=QUICK_TARGET_RECORDS,
            quick_max_records=QUICK_MAX_RECORDS,
            quick_imported_count=0,
            imported_count=0,
            projected_count=0,
            projection_target_count=0,
            self_participant_ids=[],
            warnings=_bounded_import_warnings(
                [*warnings, *(warning for source in parsed_sources for warning in source.warnings)]
            ),
            quick_ready=False,
            created_at=now,
            updated_at=now,
            connection_id=registered.connection_id,
            importer_plugin_id=registered.plugin_id,
            importer_id=registered.importer_id,
            importer_format_version=registered.spec.format_version,
        )
        try:
            return await self._store.create_preview(job=job, records=records)
        except ValueError as exc:
            if str(exc) != "history_import_source_identity_conflict":
                raise
            logger.warning(
                "History importer reused an identity with different content",
                plugin_id=registered.plugin_id,
                importer_id=registered.importer_id,
                error_type=type(exc).__name__,
            )
            raise HistoryImportValidationError("history_importer_invalid_output") from exc

    async def _invoke_history_importer(
        self,
        registered: RegisteredHistoryImporter,
        resolved_paths: list[Path],
        *,
        lifecycle_generation: int,
        start_month: str | None,
        end_month: str | None,
    ) -> Any:
        """Run one parser off-loop while retaining its slot until worker exit."""

        await self._importer_parse_slots.acquire()
        if (
            not self._accepting_importer_previews
            or lifecycle_generation != self._importer_lifecycle_generation
        ):
            self._importer_parse_slots.release()
            raise HistoryImportValidationError("history_importer_not_available")
        try:
            task = asyncio.create_task(
                asyncio.to_thread(
                    _run_history_importer_in_worker,
                    registered,
                    resolved_paths,
                    start_month,
                    end_month,
                ),
                name=f"history-import-parser:{registered.connection_id}:{registered.importer_id}",
            )
        except BaseException:
            self._importer_parse_slots.release()
            raise
        self._importer_parse_tasks.add(task)
        task.add_done_callback(self._finish_importer_parse_task)
        return await asyncio.shield(task)

    def _finish_importer_parse_task(self, task: asyncio.Task[Any]) -> None:
        """Release capacity only after the underlying thread has returned."""

        self._importer_parse_tasks.discard(task)
        self._importer_parse_slots.release()
        if not task.cancelled():
            task.exception()

    async def drain_importer_parse_tasks(self) -> None:
        """Give active parser workers a bounded chance to finish during shutdown."""

        tasks = set(self._importer_parse_tasks)
        if not tasks:
            return
        _done, pending = await asyncio.wait(
            tasks,
            timeout=IMPORTER_PARSE_SHUTDOWN_GRACE_SECONDS,
        )
        if pending:
            logger.warning(
                "History importer workers remain active after shutdown grace period",
                process_id=os.getpid(),
                pending_worker_count=len(pending),
            )

    async def get_source_preview(
        self,
        *,
        job_id: str,
        source_id: str,
    ) -> HistoryImportSourcePreview:
        """Return a bounded preview for one file without changing its selection."""

        async with self.jobs._operation():
            return await self._get_source_preview(
                job_id=job_id,
                source_id=source_id,
            )

    async def _get_source_preview(
        self,
        *,
        job_id: str,
        source_id: str,
    ) -> HistoryImportSourcePreview:
        """Load one source preview while the service operation boundary is held."""

        job = await self.jobs._get_job(job_id)
        if source_id not in job.source_ids:
            raise HistoryImportValidationError("history_import_source_not_found")
        source = next(item for item in job.sources if item.source_id == source_id)
        loaded = await self._store.list_source_records(
            job_id=job_id,
            source_id=source_id,
            limit=SOURCE_PREVIEW_MAX_RECORDS + 1,
        )
        truncated = len(loaded) > SOURCE_PREVIEW_MAX_RECORDS
        remaining_chars = SOURCE_PREVIEW_MAX_CHARS
        records: list[HistoryImportRecord] = []
        for record in loaded[:SOURCE_PREVIEW_MAX_RECORDS]:
            if remaining_chars <= 0:
                truncated = True
                break
            content = record.content
            if len(content) > remaining_chars:
                content = content[:remaining_chars]
                truncated = True
            records.append(replace(record, content=content))
            remaining_chars -= len(content)
        return HistoryImportSourcePreview(
            source_id=source_id,
            source_name=source.source_name,
            detected_kind=source.detected_kind,
            records=records,
            truncated=truncated,
        )
