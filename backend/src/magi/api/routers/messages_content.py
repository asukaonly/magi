"""Attachment, history, and trace routes for chat messages."""

from __future__ import annotations

import os
import secrets
import weakref
from typing import Annotated, Any, Dict, Optional, Protocol
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from ...runtime_trace.chat_trace.provider import get_chat_trace_read_service
from magi.core.chat_assets.io import (
    aopen_managed_chat_attachment,
    stream_managed_chat_file,
)
from magi.core.chat_assets.paths import normalize_chat_asset_component
from ...core.logger import get_logger
from magi.api.runtime_dependencies import (
    get_api_runtime_dependencies,
    require_chat_forgetting_service,
    require_chat_read_service,
)
from ...core.client_models import TurnSnapshot
from ...llm.task_usage import TaskUsage
from ...runtime_trace.chat_trace.models import ExecutionTraceSnapshot
from ...i18n import t
from ...memory.provider import get_unified_memory
from ...memory.recall_citations import visible_citations
from ...identity import CANONICAL_LOCAL_USER as DEFAULT_USER_ID
from ...core.chat_cleanup import ChatSurfaceCleanupPendingError
from ...utils.runtime import get_runtime_paths
from .messages_common import get_chat_attachment_ingestion_service, require_session_id
from .messages_models import ClearHistoryResponse, HistoryPageResponse, TraceResponse
from ...core.chat_read_models import InvalidPageCursor, StalePageCursor

message_content_router = APIRouter()
logger = get_logger(__name__)


_ATTACHMENT_FILE = File(...)


@message_content_router.post("/session/{session_id}/attachments", response_model=Dict[str, Any])
async def upload_chat_attachment(
    session_id: str,
    user_id: str = Form(default=DEFAULT_USER_ID),
    turn_id: str = Form(...),
    file: UploadFile = _ATTACHMENT_FILE,
):
    """Upload one desktop chat attachment into managed local storage."""
    resolved_session_id = require_session_id(session_id)
    resolved_turn_id = require_session_id(turn_id)
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=400,
            detail=t("chat.attachments.empty_file", fallback="Empty file is not allowed."),
        )

    service = get_chat_attachment_ingestion_service()
    try:
        resolved_session_id = normalize_chat_asset_component(
            resolved_session_id,
            label="session_id",
        )
        resolved_turn_id = normalize_chat_asset_component(
            resolved_turn_id,
            label="turn_id",
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=t(
                "chat.attachments.invalid_request",
                fallback="The attachment request is invalid.",
            ),
        ) from exc
    try:
        attachment_payload = await service.ingest_uploaded_attachment(
            user_id=user_id,
            session_id=resolved_session_id,
            turn_id=resolved_turn_id,
            original_name=file.filename or "",
            content=content,
            mime_type=file.content_type or "application/octet-stream",
        )
        if attachment_payload is None:
            raise HTTPException(
                status_code=404,
                detail=t(
                    "chat.attachments.session_not_found",
                    fallback="Chat session not found.",
                ),
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "success": True,
        "message": t("chat.attachments.uploaded", fallback="Attachment uploaded"),
        "data": {
            "user_id": user_id,
            "session_id": resolved_session_id,
            "turn_id": resolved_turn_id,
            "attachment": attachment_payload,
        },
    }


@message_content_router.get("/session/{session_id}/attachments/{attachment_id}/content")
async def get_chat_attachment_content(
    session_id: str,
    attachment_id: str,
    user_id: str = Query(default=DEFAULT_USER_ID),
):
    """Serve one persisted chat attachment from managed local storage."""
    try:
        resolved_session_id = normalize_chat_asset_component(
            require_session_id(session_id),
            label="session_id",
        )
        resolved_attachment_id = normalize_chat_asset_component(
            require_session_id(attachment_id),
            label="attachment_id",
        )
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail=t(
                "chat.attachments.invalid_request",
                fallback="The attachment request is invalid.",
            ),
        ) from None
    read_service = require_chat_read_service()
    attachment = await read_service.aget_attachment_payload(
        user_id,
        resolved_session_id,
        resolved_attachment_id,
    )
    if not isinstance(attachment, dict):
        raise HTTPException(
            status_code=404, detail=t("chat.attachments.not_found", fallback="Attachment not found")
        )

    original_name = str(attachment.get("original_name") or "").strip()
    handle = await aopen_managed_chat_attachment(
        attachment.get("storage_path"),
        session_id=resolved_session_id,
        turn_id=attachment.get("turn_id"),
        attachment_id=resolved_attachment_id,
        original_name=original_name,
        runtime_paths=get_runtime_paths(),
    )
    if handle is None:
        raise HTTPException(
            status_code=404,
            detail=t("chat.attachments.file_not_found", fallback="Attachment file not found"),
        )

    filename = original_name or f"{resolved_attachment_id}.bin"
    encoded_filename = quote(filename, safe="")
    content_disposition = (
        f'attachment; filename="{filename}"'
        if encoded_filename == filename
        else f"attachment; filename*=utf-8''{encoded_filename}"
    )
    try:
        content_length = os.fstat(handle.fileno()).st_size
        response = StreamingResponse(
            stream_managed_chat_file(handle),
            media_type=str(attachment.get("mime_type") or "application/octet-stream").strip()
            or "application/octet-stream",
            headers={
                "content-disposition": content_disposition,
                "content-length": str(content_length),
            },
            background=BackgroundTask(handle.close),
        )
        weakref.finalize(response, handle.close)
        return response
    except BaseException:
        handle.close()
        raise


# A chat revision alone cannot authorize cached citations after a memory
# withdrawal or service restart. Keep keyset pagination internal to chat.
_HISTORY_INSTANCE = secrets.token_hex(6)


def _citation_epoch(memory: Any) -> str | None:
    epoch = getattr(memory, "memory_operation_epoch", None)
    if not callable(epoch):
        return None
    version = getattr(memory.l1, "mutation_version", 0)
    return f"{_HISTORY_INSTANCE}.{epoch()}.{version}:"


async def _filter_history_citations(page: dict[str, Any], *, memory: Any, user_id: str) -> None:
    """Revalidate citation payloads without changing independent transcript text."""
    snapshots: list[tuple[dict[str, Any], list[Any]]] = []
    for message in page["messages"]:
        payload = message.get("payload")
        if not isinstance(payload, dict):
            continue
        payload.pop("_recall_snapshot_pruned", None)
        items = payload.pop("recalled_memories", None)
        if not isinstance(items, list) or not items:
            payload.pop("recalled_memory_summary", None)
            continue
        snapshots.append((payload, items))
    if not snapshots:
        return
    allowed = await visible_citations(
        memory,
        [item for _, items in snapshots for item in items if isinstance(item, dict)],
        user_id=user_id,
        is_local=True,
    )
    allowed_ids = {id(item) for item in allowed}
    for payload, items in snapshots:
        kept = [item for item in items if id(item) in allowed_ids]
        if len(kept) != len(items):
            payload.pop("recalled_memory_summary", None)
        if kept:
            payload["recalled_memories"] = kept


@message_content_router.get("/history", response_model=HistoryPageResponse)
async def get_conversation_history(
    user_id: str = DEFAULT_USER_ID,
    session_id: Optional[str] = Query(default=None, description="Session ID"),
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[str | None, Query(min_length=1, max_length=4096)] = None,
    known_revision: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    turn_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
):
    """Read a bounded history page or validate a cached snapshot."""
    try:
        read_service = require_chat_read_service()
        resolved_session_id = require_session_id(session_id)
        try:
            memory = get_unified_memory()
        except RuntimeError:
            memory = None
        stamp = _citation_epoch(memory)
        cached = known_revision[len(stamp):] if stamp and known_revision and known_revision.startswith(stamp) else None
        page = await read_service.aget_history_page(
            user_id, resolved_session_id, limit, before, cached, turn_id,
        )
        await _filter_history_citations(page, memory=memory, user_id=user_id)
        if stamp != _citation_epoch(memory):
            raise StalePageCursor("Memory changed while reading chat citations")
        if stamp:
            page["revision"] = stamp + page["revision"]
        return page
    except StalePageCursor as exc:
        raise HTTPException(status_code=409, detail={"code": "stale_page_cursor", "message": str(exc)}) from exc
    except InvalidPageCursor as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_page_cursor", "message": str(exc)}) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Conversation history unavailable") from exc


class _ChatTurns(Protocol):
    async def aget_turn_snapshot(self, user_id: str, session_id: str, turn_id: str) -> TurnSnapshot: ...


async def _task_usage(chat: _ChatTurns, snapshot: ExecutionTraceSnapshot) -> TaskUsage | None:
    """Resolve accounting only for live turns from this conversation's own journal."""
    root = snapshot.task_root_turn_id
    ledger = get_api_runtime_dependencies().llm_usage_store
    if root is None or ledger is None:
        return None

    async def accepted(turn_id: str) -> bool:
        turn = await chat.aget_turn_snapshot(snapshot.user_id, snapshot.session_id, turn_id)
        return (turn.session_id, turn.turn_id, turn.acceptance) == (snapshot.session_id, turn_id, "accepted")

    try:
        if not await accepted(root):
            return None
        usage = await ledger.get_task_usage(root_kind="chat", root_id=root)
        if usage is None or not await accepted(snapshot.turn_id):
            return None
        if root != snapshot.turn_id and not await accepted(root):
            return None
        return usage
    except Exception as exc:
        logger.warning("Task usage unavailable for chat trace", error_type=type(exc).__name__)
        return None


@message_content_router.get("/trace", response_model=TraceResponse)
async def get_execution_trace(
    user_id: str = DEFAULT_USER_ID,
    session_id: Optional[str] = Query(default=None, description="Session ID"),
    turn_id: str = Query(..., min_length=1, max_length=128, description="Turn ID for the target user message"),
) -> TraceResponse:
    """Get the execution detail for one turn and observed usage across its task."""
    chat = require_chat_read_service()
    session = require_session_id(session_id)
    snapshot = await get_chat_trace_read_service().aget_trace_snapshot(
        user_id=user_id, session_id=session, turn_id=turn_id,
    )
    if snapshot is not None and (
        snapshot.user_id, snapshot.session_id, snapshot.turn_id, snapshot.summary.turn_id,
    ) != (user_id, session, turn_id, turn_id):
        snapshot = None
    logger.info(
        "Chat trace read completed",
        user_id=user_id,
        session_id=session,
        turn_id=turn_id,
        found=snapshot is not None,
        trace_available=snapshot is not None and snapshot.summary.trace_available,
        canonical_run_events=snapshot is not None and snapshot.root.metadata.get("canonical_run_events") is True,
    )
    return TraceResponse(
        success=snapshot is not None, user_id=user_id, session_id=session, turn_id=turn_id,
        trace=snapshot.to_dict() if snapshot is not None else None,
        task_usage=await _task_usage(chat, snapshot) if snapshot is not None else None,
    )


@message_content_router.post(
    "/history/clear",
    response_model=ClearHistoryResponse,
)
async def clear_conversation_history(
    user_id: str = DEFAULT_USER_ID,
    session_id: Optional[str] = Query(default=None, description="Session ID"),
):
    """Permanently clear the current immutable conversation snapshot."""
    resolved_session_id = require_session_id(session_id)
    cleanup_pending = False
    try:
        cleared = await require_chat_forgetting_service().clear_history(
            user_id=user_id,
            session_id=resolved_session_id,
        )
    except ChatSurfaceCleanupPendingError as exc:
        if exc.session_id != resolved_session_id:
            raise
        cleared_message_ids = list(exc.message_ids)
        cleared_turn_ids = list(exc.turn_ids)
        cleanup_pending = True
    else:
        if not cleared:
            raise HTTPException(status_code=404, detail="Chat session not found")
        cleared_message_ids = list(cleared.message_ids)
        cleared_turn_ids = list(cleared.turn_ids)
    return {
        "success": True,
        "message": t("chat.history.cleared", fallback="Conversation history cleared"),
        "user_id": user_id,
        "session_id": resolved_session_id,
        "cleared_message_ids": cleared_message_ids,
        "cleared_turn_ids": cleared_turn_ids,
        "cleanup_pending": cleanup_pending,
    }


__all__ = [
    "clear_conversation_history",
    "get_chat_attachment_content",
    "get_conversation_history",
    "get_execution_trace",
    "message_content_router",
    "upload_chat_attachment",
]
