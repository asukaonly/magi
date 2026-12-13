"""Shared image upload helpers for memory-facing routes."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, UploadFile, status

from ....memory.manual_entries.asset_ports import ImageAssetRepository, asset_io
from ....memory.manual_entries.asset_types import (
    ACCEPTED_CONTENT_TYPES,
    KNOWN_UNSUPPORTED_CONTENT_TYPES,
    MAX_UPLOAD_BYTES,
)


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


async def store_uploaded_image_asset(file: UploadFile, asset_store: ImageAssetRepository) -> dict[str, Any]:
    """Validate and store one uploaded image using the memory asset store."""
    data, content_type = await read_uploaded_image(file)
    asset_ref = await asset_io(asset_store.store_bytes, data, content_type=content_type)
    return {
        "asset_ref": asset_ref,
        "content_type": content_type,
        "byte_size": len(data),
    }
