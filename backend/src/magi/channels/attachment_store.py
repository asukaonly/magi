"""Clear-aware adapter for channel-owned inbound attachments."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.channels import (
    ChannelInboundContext,
    ChannelInboundRejectedError,
    ChannelInboundRejectionReason,
)

from .ingress_boundary import ChannelIngressBoundary
from .private_access import is_owner_binding


class GuardedChannelAttachmentStore:
    """Protect the chat attachment store with the channel ingress boundary."""

    def __init__(
        self,
        *,
        delegate: Any,
        session_mapper: Any,
        ingress_boundary: ChannelIngressBoundary,
    ) -> None:
        self._session_mapper = session_mapper
        self._delegate = delegate
        self._ingress_boundary = ingress_boundary

    async def store_attachment(
        self,
        *,
        inbound_context: ChannelInboundContext,
        session_id: str,
        turn_id: str,
        kind: str,
        original_name: str,
        content: bytes,
        mime_type: str,
    ) -> dict[str, Any]:
        async with self._ingress_boundary.operation(inbound_context):
            mapping = await self._session_mapper.lookup_by_session(session_id)
            if (not is_owner_binding(mapping) or mapping.channel_type != inbound_context.channel_type
                    or mapping.magi_session_id != session_id):
                raise ChannelInboundRejectedError(
                    ChannelInboundRejectionReason.INVALID_METADATA, "Attachment requires a verified private session",
                )
            result = await self._delegate.store_attachment(
                session_id=session_id,
                turn_id=turn_id,
                kind=kind,
                original_name=original_name,
                content=content,
                mime_type=mime_type,
            )
            if not isinstance(result, dict):
                raise TypeError("Channel attachment store returned an invalid payload")
            return dict(result)


__all__ = ["GuardedChannelAttachmentStore"]
