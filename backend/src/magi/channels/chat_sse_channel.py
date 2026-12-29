"""Write host chat output to the authenticated product notification feed."""

from __future__ import annotations

import time

from magi_plugin_sdk.channels import Channel, ChannelInboundClearStrategy, ChannelTarget
from magi_plugin_sdk.delivery import DeliveryChunk, DeliveryContent, DeliveryReceipt

from ..runtime_trace import RuntimeNotificationRecord, RuntimeTraceStore
from ..runtime_trace.notification_payloads import (
    AGENT_RESPONSE,
    AGENT_RESPONSE_CHUNK,
    agent_response_chunk_payload,
    agent_response_payload,
    build_notification_record,
)


class ChatSseChannel(Channel[DeliveryContent]):
    """Publish chat replies and stream events with their session and turn identity."""

    supports_streaming = True
    supports_attachments = True
    inbound_clear_strategy = ChannelInboundClearStrategy.INTERNAL
    CHANNEL_TYPE = "chat_sse"

    def __init__(self, *, trace_store: RuntimeTraceStore) -> None:
        if trace_store is None:
            raise ValueError("Chat delivery requires a notification store")
        self._trace_store = trace_store

    @property
    def channel_type(self) -> str:
        return self.CHANNEL_TYPE

    async def start(self) -> None:
        """The service owns the notification feed lifecycle."""

    async def stop(self) -> None:
        """The service owns the notification feed lifecycle."""

    async def send_typing_indicator(self, target: ChannelTarget) -> None:
        """The client renders activity from the stream."""

    async def _publish(self, target: ChannelTarget, record: RuntimeNotificationRecord) -> None:
        if target.channel_type != self.channel_type or not target.magi_session_id or not target.magi_user_id:
            raise ValueError("Chat delivery requires its own channel, session and user")
        notification_id = await self._trace_store.append_notification(record)
        if type(notification_id) is not int or notification_id <= 0:
            raise RuntimeError("The notification store did not confirm the chat event")

    async def deliver(self, target: ChannelTarget, content: DeliveryContent) -> DeliveryReceipt:
        """Confirm only an accepted feed record. This does not prove a device read."""
        user_id, session_id = target.magi_user_id, target.magi_session_id
        extra_fields: dict[str, object] = {
            "turn_id": content.turn_id,
            "message_id": content.message_id,
            "message_kind": content.message_kind,
            "persona_id": content.persona_id,
            "trace_summary": content.trace_summary,
            "ux_plan": content.ux_plan,
            "message_payload": content.message_payload,
        }
        if content.trace_available:
            extra_fields["trace_available"] = True
        await self._publish(
            target,
            build_notification_record(
                channel=AGENT_RESPONSE,
                user_id=user_id,
                session_id=session_id,
                turn_id=content.turn_id,
                payload=agent_response_payload(
                    user_id=user_id,
                    session_id=session_id,
                    content=content.text,
                    attachments=[dict(a) for a in content.attachments] or None,
                    extra_fields=extra_fields,
                ),
                created_at_ms=int(time.time() * 1000),
            ),
        )
        return DeliveryReceipt(
            channel_id=self.channel_type,
            external_message_id=None,
            delivered_at_ms=int(time.time() * 1000),
            magi_session_id=session_id,
            delivery_id=content.delivery_id,
        )

    async def deliver_chunk(self, target: ChannelTarget, chunk: DeliveryChunk) -> None:
        """One notification carries the event and its stream boundary together."""
        user_id, session_id = target.magi_user_id, target.magi_session_id
        turn_id = chunk.turn_id or ""
        await self._publish(
            target,
            build_notification_record(
                channel=AGENT_RESPONSE_CHUNK,
                user_id=user_id,
                session_id=session_id,
                turn_id=turn_id,
                payload=agent_response_chunk_payload(
                    user_id=user_id,
                    session_id=session_id,
                    turn_id=turn_id,
                    event=chunk.event if chunk.event is not None else {"kind": "text_delta", "text": chunk.text},
                    is_final=chunk.is_final,
                    seq=chunk.seq,
                    persona_id=chunk.persona_id,
                ),
                created_at_ms=int(time.time() * 1000),
            ),
        )


__all__ = ["ChatSseChannel"]
