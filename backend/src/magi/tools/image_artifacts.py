"""Bounded image transfer between providers, workspaces and managed chat assets."""

from __future__ import annotations

import asyncio
import base64
import binascii
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from magi_plugin_sdk.capability_tools import GeneratedImages
from magi_plugin_sdk.image_generation import (
    MAX_IMAGE_ATTACHMENT_BYTES, ImageArtifact, ImageGenerationResponse, ImageGenInvalidParameterError,
)

from magi.core.chat_assets.io import open_managed_chat_attachment
from magi.core.tool_context import ToolExecutionContext
from magi.utils.workspace_access import workspace_error

from .attachment_read import AttachmentReader


def _read_reference(session: str, attachment: dict[str, Any], remaining: int) -> bytes:
    handle = open_managed_chat_attachment(
        attachment.get("storage_path"), session_id=session, turn_id=attachment["turn_id"],
        attachment_id=attachment["attachment_id"], original_name=attachment.get("original_name"),
    )
    if handle is None:
        raise FileNotFoundError("Missing managed image.")
    with handle:
        limit = min(remaining, MAX_IMAGE_ATTACHMENT_BYTES)
        content = handle.read(limit + 1)
    if not content or len(content) > limit:
        raise ImageGenInvalidParameterError("Reference image size is invalid.", field="reference_attachment_ids")
    return content


async def read_references(reader: AttachmentReader | None, keys: tuple[str, ...]) -> list[bytes]:
    """Resolve only the requested assets, retaining their declared order."""
    remaining = 47 * 1024 * 1024  # Allow base64 and metadata within the provider's 64 MiB body.
    references: list[bytes] = []
    for key in keys:
        try:
            attachment = await reader.resolve(key) if reader else None
            if reader is None or not attachment or attachment.get("kind") != "image":
                raise FileNotFoundError("Image unavailable.")
            content = await asyncio.to_thread(_read_reference, reader.session, attachment, remaining)
        except (OSError, ValueError) as exc:
            raise ImageGenInvalidParameterError(
                "Image attachment is not available in this chat.", field="reference_attachment_ids",
            ) from exc
        references.append(content)
        remaining -= len(content)
    return references


async def _download_image_url(url: str, *, fallback_mime: str, proxy_url: str | None) -> tuple[bytes, str]:
    if urlsplit(url).scheme not in {"http", "https"}:
        raise ValueError("Unsupported provider image address.")
    async with httpx.AsyncClient(
        proxy=proxy_url, timeout=30, follow_redirects=True, trust_env=False,
    ) as client, client.stream("GET", url) as response:
        response.raise_for_status()
        mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if mime and not mime.startswith("image/") and mime != "application/octet-stream":
            raise ValueError("Provider did not return an image.")
        if int(response.headers.get("content-length") or 0) > MAX_IMAGE_ATTACHMENT_BYTES:
            raise ValueError("Provider image exceeds the size limit.")
        data = bytearray()
        async for chunk in response.aiter_bytes():
            if len(data) + len(chunk) > MAX_IMAGE_ATTACHMENT_BYTES:
                raise ValueError("Provider image exceeds the size limit.")
            data.extend(chunk)
    return bytes(data), mime if mime.startswith("image/") else fallback_mime


async def _image_content(image: ImageArtifact, proxy_url: str | None) -> tuple[bytes, str]:
    if image.b64:
        if len(image.b64) > 4 * ((MAX_IMAGE_ATTACHMENT_BYTES + 2) // 3):
            raise ValueError("Provider image exceeds the size limit.")
        try:
            return base64.b64decode(image.b64, validate=True), image.mime
        except binascii.Error as exc:
            raise ValueError("Invalid provider image data.") from exc
    if image.url:
        return await _download_image_url(image.url, fallback_mime=image.mime, proxy_url=proxy_url)
    raise ValueError("Missing image data.")


def _write_image(workspace: str, content: bytes, mime: str) -> Path:
    if not content or len(content) > MAX_IMAGE_ATTACHMENT_BYTES:
        raise ValueError("Provider image size is invalid.")
    folder = Path(workspace).resolve() / "generated_images"
    if workspace_error("image-generation", {}, workspace) or folder.is_symlink():
        raise PermissionError("Image output directory changed.")
    folder.mkdir(exist_ok=True)
    if folder.resolve(strict=True) != folder:
        raise PermissionError("Image output directory changed.")
    extension = {"image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime.lower(), ".png")
    path = folder / f"{uuid4().hex}{extension}"
    with path.open("xb") as target:
        target.write(content)
    return path


async def persist_images(
    result: ImageGenerationResponse, host: ToolExecutionContext, workspace: str, proxy_url: str | None,
) -> GeneratedImages:
    """Produce a result only after materializing every provider artifact."""
    chat = host.capabilities.chat if host.capabilities else None
    turn, session = host.env_vars.get("turn_id"), host.caller_session_id
    attachments: list[dict[str, object]] = []
    artifacts: list[dict[str, Any]] = []
    for index, image in enumerate(result.images):
        content, mime = await _image_content(image, proxy_url)
        path = await asyncio.to_thread(_write_image, workspace, content, mime)
        artifact: dict[str, Any] = {
            "index": index, "mime": mime, "path": str(path), "url": image.url,
            "seed": image.seed, "revised_prompt": image.revised_prompt,
        }
        if chat and session and turn and host.caller_user_id:
            if workspace_error("image-generation", {}, workspace) or path.resolve(strict=True) != path:
                raise PermissionError("Image output directory changed.")
            attachment = await chat.ingest_local_file(
                session_id=session, turn_id=turn, file_path=str(path), original_name=path.name, mime_type=mime,
            )
            attachments.append(attachment)
            artifact["attachment_id"] = attachment["attachment_id"]
        artifacts.append({key: value for key, value in artifact.items() if value is not None})
    return GeneratedImages(model=result.model, artifacts=artifacts, chat_attachments=attachments)
