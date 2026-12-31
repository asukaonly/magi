"""Host-owned preview and lifecycle routes for one-shot history imports."""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import HTTPException, Response, status
from magi_plugin_sdk.history_imports import MAX_HISTORY_IMPORT_SOURCES
from pydantic import BaseModel, ConfigDict, Field

from ....llm import LLMScenario
from ....llm.foreground import reserve_foreground
from ....memory.history_imports.markdown_parser import DOCUMENT_AUTHOR
from ....memory.history_imports.models import HistoryImportDetectedKind, HistoryImportStatus
from ....memory.history_imports.service import (
    RECENT_IMPORT_PREVIEW_LIMIT,
    HistoryImportNotFoundError,
    HistoryImportValidationError,
)
from ....memory.provider import get_history_import_service
from ...services.file_transfers import TransferError, consume_history_uploads
from .router import memory_router


class MarkdownHistoryPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_ids: list[str] = Field(min_length=1, max_length=50)


class HistoryImportConfirmBody(BaseModel):
    confirm_personal_writing: bool = False
    anticipate_recall: bool = False
    included_source_ids: list[str] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_IMPORT_SOURCES,
    )
    self_participant_ids: list[str] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_IMPORT_SOURCES,
    )


class HistoryImportSelectionBody(BaseModel):
    included_source_ids: list[str] = Field(
        default_factory=list,
        max_length=MAX_HISTORY_IMPORT_SOURCES,
    )


class HistoryImportParticipantResponse(BaseModel):
    participant_id: str
    display_name: str
    is_document_author: bool
    message_count: int
    meaningful_count: int
    sample: str


class HistoryImportRecordPreviewResponse(BaseModel):
    source_id: str
    source_name: str
    session_id: str
    session_seq: int
    speaker_id: str
    speaker_name: str
    is_document_author: bool
    content: str
    event_at: float
    timestamp_confidence: str


class HistoryImportSourceSummaryResponse(BaseModel):
    source_id: str
    source_name: str
    detected_kind: HistoryImportDetectedKind
    record_count: int
    meaningful_count: int
    first_event_at: float
    last_event_at: float
    timestamp_confidence: str
    sample: str
    included: bool


class HistoryImportSourcePreviewResponse(BaseModel):
    source_id: str
    source_name: str
    detected_kind: HistoryImportDetectedKind
    records: list[HistoryImportRecordPreviewResponse]
    truncated: bool


class HistoryImportEventResponse(BaseModel):
    event_id: str = Field(min_length=1)
    event_type: str
    source: Literal["history_import"]
    author_type: str | None
    timestamp: float
    content: str = Field(min_length=1)
    metadata_json: dict[str, Any]


class HistoryImportEventsResponse(BaseModel):
    job_id: str
    items: list[HistoryImportEventResponse] = Field(max_length=RECENT_IMPORT_PREVIEW_LIMIT)


class HistoryImportWarningSummaryResponse(BaseModel):
    total_count: int
    codes: list[str]
    truncated: bool


class HistoryImportJobResponse(BaseModel):
    job_id: str
    source_type: str
    source_ids: list[str]
    included_source_ids: list[str]
    detected_kind: HistoryImportDetectedKind
    status: HistoryImportStatus
    total_records: int
    meaningful_records: int
    quick_target_records: int
    quick_max_records: int
    quick_imported_count: int
    imported_count: int
    projected_count: int
    projection_target_count: int = Field(ge=0)
    self_participant_ids: list[str]
    connection_id: str | None
    importer_plugin_id: str | None
    importer_id: str | None
    warning_summary: HistoryImportWarningSummaryResponse
    quick_ready: bool
    error_code: str | None
    created_at: float
    updated_at: float
    participants: list[HistoryImportParticipantResponse]
    sources: list[HistoryImportSourceSummaryResponse]
    preview_records: list[HistoryImportRecordPreviewResponse]


class HistoryImportAppendResponse(BaseModel):
    job: HistoryImportJobResponse
    added_source_count: int
    duplicate_source_count: int


class HistoryImporterResponse(BaseModel):
    connection_display_name: str | None
    connection_id: str
    plugin_id: str
    importer_id: str
    display_name: str
    display_name_i18n: dict[str, str]
    description: str
    description_i18n: dict[str, str]
    accepted_extensions: list[str]
    participant_identity_scope: Literal["source", "export"]
    export_help_url: str | None
    month_timezone: str | None


class HistoryImporterPreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
    resource_ids: list[str] = Field(min_length=1, max_length=10)
    start_month: str | None = Field(default=None, max_length=7)
    end_month: str | None = Field(default=None, max_length=7)


def _resolve_history_import_service() -> Any:
    try:
        return get_history_import_service()
    except RuntimeError:
        return None


def _response(job: Any) -> HistoryImportJobResponse:
    return HistoryImportJobResponse(
        job_id=job.job_id,
        source_type=job.source_type,
        source_ids=list(job.source_ids),
        included_source_ids=list(job.included_source_ids),
        detected_kind=job.detected_kind,
        status=job.status,
        total_records=job.total_records,
        meaningful_records=job.meaningful_records,
        quick_target_records=job.quick_target_records,
        quick_max_records=job.quick_max_records,
        quick_imported_count=job.quick_imported_count,
        imported_count=job.imported_count,
        projected_count=job.projected_count,
        projection_target_count=job.projection_target_count,
        self_participant_ids=list(job.self_participant_ids),
        connection_id=job.connection_id,
        importer_plugin_id=job.importer_plugin_id,
        importer_id=job.importer_id,
        warning_summary=_warning_summary(job.warnings),
        quick_ready=job.quick_ready,
        error_code=job.error_text,
        created_at=job.created_at,
        updated_at=job.updated_at,
        participants=[
            HistoryImportParticipantResponse(
                participant_id=participant.participant_id,
                display_name=participant.display_name,
                is_document_author=participant.participant_id == DOCUMENT_AUTHOR,
                message_count=participant.message_count,
                meaningful_count=participant.meaningful_count,
                sample=participant.sample,
            )
            for participant in job.participants
        ],
        sources=[
            HistoryImportSourceSummaryResponse(
                source_id=source.source_id,
                source_name=source.source_name,
                detected_kind=source.detected_kind,
                record_count=source.record_count,
                meaningful_count=source.meaningful_count,
                first_event_at=source.first_event_at,
                last_event_at=source.last_event_at,
                timestamp_confidence=source.timestamp_confidence,
                sample=source.sample,
                included=source.included,
            )
            for source in job.sources
        ],
        preview_records=[
            HistoryImportRecordPreviewResponse(
                source_id=record.source_id,
                source_name=record.source_name,
                session_id=record.session_id,
                session_seq=record.session_seq,
                speaker_id=record.speaker_id,
                speaker_name=record.speaker_name,
                is_document_author=record.speaker_id == DOCUMENT_AUTHOR,
                content=record.content,
                event_at=record.event_at,
                timestamp_confidence=record.timestamp_confidence,
            )
            for record in job.preview_records
        ],
    )


def _warning_summary(warnings: list[str]) -> HistoryImportWarningSummaryResponse:
    truncation_prefix = "history_import_warnings_truncated:"
    truncation_markers = [warning for warning in warnings if warning.startswith(truncation_prefix)]
    truncated = bool(truncation_markers)
    visible_warnings = [
        warning for warning in warnings if not warning.startswith(truncation_prefix)
    ]
    total_count = len(visible_warnings)
    if truncation_markers:
        try:
            total_count = max(
                total_count,
                int(truncation_markers[-1].removeprefix(truncation_prefix)),
            )
        except ValueError:
            pass
    codes: list[str] = []
    for warning in visible_warnings:
        candidate = str(warning).partition(":")[0].strip().casefold()
        code = candidate if re.fullmatch(r"[a-z0-9_]{1,64}", candidate) else "unknown"
        if code not in codes:
            codes.append(code)
        if len(codes) >= 20:
            truncated = True
            break
    return HistoryImportWarningSummaryResponse(
        total_count=total_count,
        codes=codes,
        truncated=truncated,
    )


def _require_service() -> Any:
    service = _resolve_history_import_service()
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="history_import_unavailable",
        )
    return service


def _raise_service_error(exc: Exception) -> None:
    if isinstance(exc, TransferError):
        raise HTTPException(exc.status, detail={"error_code": exc.code}) from exc
    if isinstance(exc, HistoryImportNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=exc.reason,
        ) from exc
    if isinstance(exc, HistoryImportValidationError):
        conflict_reasons = {
            "history_import_confirmation_conflict",
            "history_import_scope_conflict",
            "history_import_speaker_role_conflict",
            "history_importer_non_append_update",
            "self_participant_locked_after_import",
            "history_import_selection_locked",
            "memory_cleared_during_import",
            "memory_changed_during_import",
        }
        raise HTTPException(
            status_code=(
                status.HTTP_409_CONFLICT
                if exc.reason in conflict_reasons
                else status.HTTP_400_BAD_REQUEST
            ),
            detail=exc.reason,
        ) from exc
    raise exc


@memory_router.post(
    "/history-imports/markdown/preview",
    response_model=HistoryImportJobResponse,
)
async def preview_markdown_history(
    body: MarkdownHistoryPreviewBody,
) -> HistoryImportJobResponse:
    try:
        async with consume_history_uploads(body.resource_ids) as files:
            job = await _require_service().preview_markdown_paths(list(files), source_names=files)
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return _response(job)


@memory_router.post(
    "/history-imports/{job_id}/markdown/append",
    response_model=HistoryImportAppendResponse,
)
async def append_markdown_history(
    job_id: str,
    body: MarkdownHistoryPreviewBody,
) -> HistoryImportAppendResponse:
    try:
        async with consume_history_uploads(body.resource_ids) as files:
            result = await _require_service().append_markdown_paths(
                job_id=job_id, paths=list(files), source_names=files,
            )
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return HistoryImportAppendResponse(
        job=_response(result.job),
        added_source_count=result.added_source_count,
        duplicate_source_count=result.duplicate_source_count,
    )


@memory_router.get(
    "/history-imports/importers",
    response_model=list[HistoryImporterResponse],
)
async def list_history_importers() -> list[HistoryImporterResponse]:
    service = _require_service()
    return [
        HistoryImporterResponse(
            connection_id=item.connection_id,
            connection_display_name=service.connection_display_name(item.connection_id),
            plugin_id=item.plugin_id,
            importer_id=item.importer_id,
            display_name=item.spec.display_name,
            display_name_i18n=dict(item.spec.display_name_i18n),
            description=item.spec.description,
            description_i18n=dict(item.spec.description_i18n),
            accepted_extensions=list(item.spec.accepted_extensions),
            participant_identity_scope=item.spec.participant_identity_scope,
            export_help_url=item.spec.export_help_url,
            month_timezone=item.spec.month_timezone,
        )
        for item in service.list_importers()
    ]


@memory_router.post(
    "/history-imports/importers/{plugin_id}/{importer_id}/preview",
    response_model=HistoryImportJobResponse,
)
async def preview_importer_history(
    plugin_id: str,
    importer_id: str,
    body: HistoryImporterPreviewBody,
) -> HistoryImportJobResponse:
    try:
        async with consume_history_uploads(body.resource_ids) as files:
            job = await _require_service().preview_importer_paths(
                plugin_id=plugin_id,
                importer_id=importer_id,
                connection_id=body.connection_id,
                start_month=body.start_month,
                end_month=body.end_month,
                paths=list(files),
            )
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return _response(job)


@memory_router.get(
    "/history-imports",
    response_model=list[HistoryImportJobResponse],
)
async def list_history_imports() -> list[HistoryImportJobResponse]:
    jobs = await _require_service().list_jobs()
    return [_response(job) for job in jobs]


@memory_router.get(
    "/history-imports/{job_id}",
    response_model=HistoryImportJobResponse,
)
async def get_history_import(job_id: str) -> HistoryImportJobResponse:
    try:
        job = await _require_service().get_job(job_id)
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return _response(job)


@memory_router.get(
    "/history-imports/{job_id}/events",
    response_model=HistoryImportEventsResponse,
)
async def get_history_import_events(job_id: str) -> HistoryImportEventsResponse:
    try:
        events = await _require_service().recent_visible_events(job_id)
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return HistoryImportEventsResponse(
        job_id=job_id,
        items=[HistoryImportEventResponse.model_validate(event) for event in events],
    )


@memory_router.get(
    "/history-imports/{job_id}/source-preview",
    response_model=HistoryImportSourcePreviewResponse,
)
async def get_history_import_source_preview(
    job_id: str,
    source_id: str,
) -> HistoryImportSourcePreviewResponse:
    try:
        preview = await _require_service().get_source_preview(
            job_id=job_id,
            source_id=source_id,
        )
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return HistoryImportSourcePreviewResponse(
        source_id=preview.source_id,
        source_name=preview.source_name,
        detected_kind=preview.detected_kind,
        records=[
            HistoryImportRecordPreviewResponse(
                source_id=record.source_id,
                source_name=record.source_name,
                session_id=record.session_id,
                session_seq=record.session_seq,
                speaker_id=record.speaker_id,
                speaker_name=record.speaker_name,
                is_document_author=record.speaker_id == DOCUMENT_AUTHOR,
                content=record.content,
                event_at=record.event_at,
                timestamp_confidence=record.timestamp_confidence,
            )
            for record in preview.records
        ],
        truncated=preview.truncated,
    )


@memory_router.patch(
    "/history-imports/{job_id}/selection",
    response_model=HistoryImportJobResponse,
)
async def update_history_import_selection(
    job_id: str,
    body: HistoryImportSelectionBody,
) -> HistoryImportJobResponse:
    try:
        job = await _require_service().update_selection(
            job_id=job_id,
            included_source_ids=body.included_source_ids,
        )
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return _response(job)


@memory_router.post(
    "/history-imports/{job_id}/confirm",
    response_model=HistoryImportJobResponse,
)
async def confirm_history_import(
    job_id: str,
    body: HistoryImportConfirmBody,
) -> HistoryImportJobResponse:
    # The first L1 insert can wake cognition before confirm() returns. Keep
    # this transient UI intent out of the import scope and durable job.
    ticket = reserve_foreground(LLMScenario.AUXILIARY, ttl_seconds=5.0) if body.anticipate_recall else None
    try:
        job = await _require_service().confirm(
            job_id=job_id,
            confirm_personal_writing=body.confirm_personal_writing,
            included_source_ids=body.included_source_ids,
            self_participant_ids=body.self_participant_ids,
        )
        response = _response(job)
        if ticket and job.quick_ready and job.imported_count and job.status != "failed":
            ticket.renew(ttl_seconds=5.0)
            ticket = None  # Consumed by foreground admission or expiry.
        return response
    except Exception as exc:
        _raise_service_error(exc)
        raise
    finally:
        if ticket is not None:
            ticket.release()


@memory_router.post(
    "/history-imports/{job_id}/resume",
    response_model=HistoryImportJobResponse,
)
async def resume_history_import(job_id: str) -> HistoryImportJobResponse:
    try:
        job = await _require_service().resume(job_id)
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return _response(job)


@memory_router.delete(
    "/history-imports/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_history_import(job_id: str, preview_only: bool = False) -> Response:
    try:
        if preview_only:
            await _require_service().discard_preview(job_id)
        else:
            await _require_service().delete(job_id)
    except Exception as exc:
        _raise_service_error(exc)
        raise
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = [
    "HistoryImportAppendResponse",
    "HistoryImportConfirmBody",
    "HistoryImportJobResponse",
    "HistoryImportParticipantResponse",
    "HistoryImportRecordPreviewResponse",
    "HistoryImportSelectionBody",
    "HistoryImportSourcePreviewResponse",
    "HistoryImportSourceSummaryResponse",
    "HistoryImportWarningSummaryResponse",
    "MarkdownHistoryPreviewBody",
    "append_markdown_history",
    "confirm_history_import",
    "delete_history_import",
    "get_history_import",
    "get_history_import_source_preview",
    "list_history_imports",
    "preview_markdown_history",
    "resume_history_import",
    "update_history_import_selection",
]
