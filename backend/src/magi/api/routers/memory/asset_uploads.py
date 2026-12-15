"""Shared image upload helpers for memory-facing routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import HTTPException, Request, UploadFile, status

from ....identity import CANONICAL_LOCAL_USER
from ....memory.assets import AssetReferenceRepository
from ....memory.manual_entries.asset_types import (
    ACCEPTED_CONTENT_TYPES,
    ASSET_SCHEME,
    KNOWN_UNSUPPORTED_CONTENT_TYPES,
    MAX_UPLOAD_BYTES,
)
from ....memory.personal_history import PersonalHistory
from . import dependencies
from .device_access import owner_device


@asynccontextmanager
async def attachment_access(request: Request, refs: list[str]) -> AsyncIterator[None]:
    """Only a visible owner or this device's fresh upload may grant a new reference."""
    normalized = [ref.strip() for ref in refs]
    managed = [ref for ref in normalized if ref.startswith(f"{ASSET_SCHEME}://")]
    if not managed:
        yield
        return
    client_id = owner_device(request)
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.asset_references is None:
        raise HTTPException(503, "Memory storage is unavailable")
    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id=client_id)
    async with memory.asset_references.claim_attachments(managed, history=history) as missing:
        if missing:
            unavailable = {managed[index] for index in missing}
            raise HTTPException(404, detail={
                "error_code": "attachment_unavailable", "message": "Image unavailable. Please upload it again.",
                "indices": [index for index, ref in enumerate(normalized) if ref in unavailable],
            })
        yield


async def read_uploaded_image(file: UploadFile) -> tuple[bytes, str]:
    """Validate one bounded image before its owner writes the bytes."""
    content_type = (file.content_type or "").lower()
    if content_type in KNOWN_UNSUPPORTED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=KNOWN_UNSUPPORTED_CONTENT_TYPES[content_type],
        )
    if content_type not in ACCEPTED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"图片格式不支持: {content_type or 'unknown'}",
        )

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"图片超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 上限",
        )
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty upload",
        )

    return data, content_type


async def store_uploaded_image_asset(
    file: UploadFile, references: AssetReferenceRepository, *, client_id: str,
) -> dict[str, Any]:
    """Validate and store one uploaded image using the memory asset store."""
    data, content_type = await read_uploaded_image(file)
    asset_ref = await references.stage_upload(data, content_type=content_type, client_id=client_id)
    return {
        "asset_ref": asset_ref,
        "content_type": content_type,
        "byte_size": len(data),
    }
