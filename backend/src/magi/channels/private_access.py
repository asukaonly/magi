"""Bind the sender of a private channel message to an owner-confirmed identity."""

from __future__ import annotations

import hashlib
import json
from typing import Any, TypeGuard

from magi_plugin_sdk.channels import (
    ChannelInboundRejectedError,
    ChannelInboundRejectionReason,
    ChannelSessionMapping,
    ChannelTarget,
)
from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt

from ..config import get_config
from ..delivery.senders import MessageChannel, MessageDeliverySender, PreparedDelivery
from ..delivery.worker import DeliveryRejected
from ..identity import CANONICAL_LOCAL_USER


def sender_id(mapping: ChannelSessionMapping) -> str:
    """Only a persisted provider identity can identify the other end of a DM."""
    try:
        metadata = json.loads(mapping.metadata_json)
    except (ValueError, TypeError):
        return ""
    sender = metadata.get("external_user_id") if isinstance(metadata, dict) else None
    return sender if isinstance(sender, str) and sender and sender == sender.strip() else ""


def owner_reference(mapping: ChannelSessionMapping) -> str | None:
    """An observed binding is a candidate until approved from the authenticated app."""
    sender = sender_id(mapping)
    if (not sender or mapping.is_group is not False or not mapping.channel_type or not mapping.external_chat_id
            or mapping.magi_user_id != CANONICAL_LOCAL_USER):
        return None
    # A session reset keeps the same recipient. Replacing a connection or sender does not.
    parts = [mapping.magi_user_id, mapping.channel_type, mapping.external_chat_id, mapping.external_thread_id, sender]
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def is_owner_binding(mapping: ChannelSessionMapping | None) -> TypeGuard[ChannelSessionMapping]:
    ref = owner_reference(mapping) if isinstance(mapping, ChannelSessionMapping) else None
    return bool(ref and ref in get_config().agent.memory.owner_channel_refs)


async def require_owner_binding(
    mapper: Any, *, channel_type: str, session_id: str | None, external_chat_id: object,
    external_user_id: object, owner_id: str = str(CANONICAL_LOCAL_USER),
) -> ChannelSessionMapping:
    """Check the current destination before resolving commands or submitting private chat."""
    mapping = await mapper.lookup_by_session(session_id) if mapper and session_id else None
    # Transport identifiers can be numeric, e.g. a Telegram chat id.
    chat = str(external_chat_id) if type(external_chat_id) in {str, int} else None
    sender = str(external_user_id) if type(external_user_id) in {str, int} else None
    if (not isinstance(mapping, ChannelSessionMapping) or mapping.magi_session_id != session_id
            or mapping.channel_type != channel_type or mapping.magi_user_id != owner_id
            or mapping.external_chat_id != chat or sender_id(mapping) != sender
            or not is_owner_binding(mapping)):
        raise ChannelInboundRejectedError(
            ChannelInboundRejectionReason.INVALID_METADATA, "Channel sender is not a verified private owner",
        )
    return mapping


class OwnerMessageSender(MessageDeliverySender):
    """Revalidate durable message and question destinations on every delivery attempt."""

    def __init__(self, channel: MessageChannel, mapper: Any) -> None:
        super().__init__(channel)
        self._mapper = mapper

    async def _check(self, target: ChannelTarget) -> None:
        mapping = await self._mapper.lookup(
            target.channel_type, target.external_chat_id, external_thread_id=target.external_thread_id,
        )
        if (not mapping or mapping.magi_user_id != target.magi_user_id
                or mapping.channel_type != target.channel_type or mapping.external_chat_id != target.external_chat_id
                or mapping.external_thread_id != target.external_thread_id or not is_owner_binding(mapping)):
            raise DeliveryRejected("PrivateRecipientUnavailable")

    async def prepare(self, target: ChannelTarget, content: DeliveryContent) -> PreparedDelivery:
        await self._check(target)
        delivery = await super().prepare(target, content)

        async def send() -> DeliveryReceipt:
            await self._check(target)
            return await delivery.send()

        return PreparedDelivery(send, retry_safe=delivery.retry_safe)
