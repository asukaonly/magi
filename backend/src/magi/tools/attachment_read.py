"""Resolve only caller-owned managed assets and release one requested page."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import AttachmentContent, CapabilityServices
from magi_plugin_sdk.storage_models.chat_asset_keys import normalize_chat_asset_component

from magi.core.chat_assets.io import open_managed_chat_attachment, open_managed_chat_derived_file
from magi.core.chat_assets.paths import build_chat_derived_path
from magi.core.tool_capabilities import ChatPort
from magi.core.tool_context import ToolExecutionContext

from .builtin.read_chat_attachment_tool import DEFAULT_ATTACHMENT_READ_LIMIT

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


@dataclass(frozen=True, slots=True)
class AttachmentReader:
    port: ChatPort
    user: str
    session: str
    required_turn: str | None

    @classmethod
    def from_host(cls, host: ToolExecutionContext) -> AttachmentReader | None:
        port = host.capabilities.chat if host.capabilities else None
        user, session = host.caller_user_id, host.caller_session_id
        turn = None if host.allow_memory_lookup else host.env_vars.get("turn_id", "").strip()
        if port is None or not user or not session or turn == "":
            return None
        return cls(port, user, session, turn)

    async def resolve(self, attachment_id: str) -> dict[str, Any]:
        asset = normalize_chat_asset_component(attachment_id, label="attachment_id")
        normalize_chat_asset_component(self.session, label="session_id")
        payload = await self.port.aget_attachment_payload(self.user, self.session, asset)
        if (
            not payload or payload.get("attachment_id") != asset
            or payload.get("session_id", self.session) != self.session
            or not isinstance(payload.get("turn_id"), str)
            or (self.required_turn is not None and payload["turn_id"] != self.required_turn)
        ):
            raise FileNotFoundError("Attachment is unavailable.")
        normalize_chat_asset_component(payload["turn_id"], label="turn_id")
        return dict(payload)

    async def read(self, attachment_id: str, offset: int, limit: int) -> AttachmentContent:
        payload = await self.resolve(attachment_id)
        fields = ("attachment_id", "turn_id", "kind", "original_name", "mime_type", "size_bytes")
        metadata = {key: payload[key] for key in fields if payload.get(key) is not None}
        if payload.get("kind") == "image":
            return AttachmentContent(metadata=metadata)

        page = await asyncio.to_thread(_read_page, self.session, payload, metadata, offset, limit)
        if page is not None:
            return page
        # An excerpt alone can satisfy a prompt preview, never a source read.
        prepared = await self.port.prepare_runtime_attachment(
            session_id=self.session, turn_id=payload["turn_id"],
            attachment={**payload, "parse_status": "pending"},
        )
        if prepared.get("parse_status") == "parsed":
            page = await asyncio.to_thread(
                _read_page, self.session, _extraction(payload, prepared), metadata, offset, limit,
            )
            if page is not None:
                return page
        return AttachmentContent(metadata=metadata, parse_status="failed")


def _extraction(payload: dict[str, Any], prepared: dict[str, Any]) -> dict[str, Any]:
    return {**payload, **{key: prepared.get(key) for key in ("character_count", "truncated", "page_count")}}


def _read_page(
    session: str, payload: dict[str, Any], metadata: dict[str, Any], offset: int, limit: int,
) -> AttachmentContent | None:
    turn, asset = payload["turn_id"], payload["attachment_id"]
    source = open_managed_chat_attachment(
        payload.get("storage_path"), session_id=session, turn_id=turn, attachment_id=asset,
        original_name=payload.get("original_name"),
    )
    if source is None:
        raise FileNotFoundError("Attachment file not found.")
    with source:
        path = build_chat_derived_path(session_id=session, turn_id=turn, attachment_id=asset)
        stream = open_managed_chat_derived_file(path, session_id=session, turn_id=turn, attachment_id=asset)
        if stream is None:
            return None
        try:
            with stream:
                raw = stream.read()
            text = raw.decode("utf-8")
        except (OSError, UnicodeError):
            return None
    expected = payload.get("character_count")
    if expected is not None and expected != len(text) and not payload.get("truncated"):
        return None
    if offset > len(text):
        raise ValueError("Attachment offset exceeds the available text.")
    return AttachmentContent(
        metadata=metadata, text=text[offset:offset + limit], offset=offset, limit=limit,
        total_chars=len(text), version=hashlib.sha256(raw).hexdigest(),
        source_truncated=bool(payload.get("truncated")), parse_status="parsed", page_count=payload.get("page_count"),
    )


def read_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    reader = AttachmentReader.from_host(host)
    if reader is None:
        return CapabilityServices()
    if parameters.get("action") == "list":
        if reader.required_turn is not None:
            return CapabilityServices()
        before = parameters.get("before")

        async def listing() -> dict[str, Any]:
            return await reader.port.list_attachments(user_id=reader.user, session_id=reader.session, before=before)

        return CapabilityServices(list_attachments=scope.once(listing))

    asset = parameters["attachment_id"]
    offset, limit = parameters.get("offset", 0), parameters.get("limit", DEFAULT_ATTACHMENT_READ_LIMIT)

    async def read() -> AttachmentContent:
        return await reader.read(asset, offset, limit)

    return CapabilityServices(read_attachment=scope.once(read))
