"""Delivery records and the host's full chat presentation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .audio import AudioOutputTarget, AudioPlaybackReceipt, AudioPlaybackState
from .channels import OutboundContent


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    """Identifier returned by ``Channel.deliver`` so the host can later
    target the same message for ``revise``/``retract``.

    ``external_message_id`` is the channel's native message identifier
    (Telegram ``message_id``, Slack ``ts``, etc.). ``None`` for
    fire-and-forget channels (webhooks, push notifications) where no
    handle is available for later operations.

    ``magi_session_id`` identifies the owning conversation. Durable sends must
    echo both this value and ``delivery_id`` from the request. A receipt confirms
    all requested content, including attachments; partial or unknown outcomes
    must raise instead of returning a success receipt.
    """

    channel_id: str
    external_message_id: str | None
    delivered_at_ms: int
    magi_session_id: str = ""
    delivery_id: str | None = None
    playback: AudioPlaybackReceipt | None = None

    def confirms(self, *, channel_id: str, session_id: str, delivery_id: str) -> bool:
        """Identify one durable delivery, independently of provider retry support."""
        return bool(delivery_id) and self.matches(
            channel_id=channel_id, session_id=session_id, delivery_id=delivery_id,
        )

    def matches(self, *, channel_id: str, session_id: str, delivery_id: str | None) -> bool:
        """Match the exact request, including the absence of a durable key."""
        return bool(
            channel_id and (delivery_id is None or (session_id and delivery_id))
            and self.channel_id == channel_id and self.magi_session_id == session_id
            and self.delivery_id == delivery_id
            and type(self.delivered_at_ms) is int and self.delivered_at_ms > 0
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "external_message_id": self.external_message_id,
            "delivered_at_ms": int(self.delivered_at_ms),
            "magi_session_id": self.magi_session_id,
            "delivery_id": self.delivery_id,
            **({"playback": {
                "channel_type": self.playback.target.channel_type,
                "target_id": self.playback.target.target_id,
                "request_id": self.playback.request_id,
                "playback_id": self.playback.playback_id,
                "state": self.playback.state.value,
            }} if self.playback is not None else {}),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> DeliveryReceipt:
        audio = payload.get("playback")
        playback = AudioPlaybackReceipt(
            target=AudioOutputTarget(audio["channel_type"], audio["target_id"]),
            request_id=audio["request_id"], playback_id=audio["playback_id"],
            state=AudioPlaybackState(audio["state"]),
        ) if audio is not None else None
        return cls(
            channel_id=str(payload["channel_id"]),
            external_message_id=payload.get("external_message_id"),
            delivered_at_ms=int(payload.get("delivered_at_ms") or 0),
            magi_session_id=str(payload.get("magi_session_id") or ""),
            delivery_id=payload.get("delivery_id"),
            playback=playback,
        )


@dataclass(frozen=True, slots=True)
class DeliveryChunk:
    """One streaming fragment of a delivery.

    ``seq`` is monotonic per (target, run); ``is_final=True`` marks the
    last chunk for this delivery. ``text`` may be empty on the final
    chunk if the channel only needs the boundary signal.

    ``turn_id`` lets streaming-capable channels (chat_sse) tag each
    chunk with the chat-side turn identifier so consumers can group
    chunks into the right active streaming bubble. Default ``None`` for
    backward compat — channels that don't need it (e.g., non-streaming
    Telegram) simply ignore it.
    """

    text: str
    is_final: bool
    seq: int
    turn_id: str | None = None
    # Phase G+1 convergence: a full stream-event dict (tool_call / reasoning /
    # status / text_flush / text_delta ...) so streaming channels can carry
    # every stream-event kind, not just text_delta. ``None`` → the channel
    # falls back to the legacy ``{"kind": "text_delta", "text": text}`` shape.
    event: dict[str, Any] | None = None
    persona_id: str | None = None


@dataclass(frozen=True, slots=True)
class DeliveryContent(OutboundContent):
    """Host delivery with chat presentation fields excluded from worker RPC."""

    turn_id: str | None = None
    message_id: str | None = None
    message_kind: str | None = None
    persona_id: str | None = None
    trace_summary: dict[str, Any] | None = None
    trace_available: bool = False
    ux_plan: dict[str, Any] | None = None
    message_payload: dict[str, Any] | None = None
    orchestration_id: str | None = None

    def outbound(self) -> OutboundContent:
        """Project only the requested output for a messaging worker."""
        return OutboundContent(
            text=self.text, attachments=self.attachments, formatting=self.formatting, delivery_id=self.delivery_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "attachments": [dict(a) for a in self.attachments],
            "formatting": self.formatting,
            "turn_id": self.turn_id,
            "message_id": self.message_id,
            "message_kind": self.message_kind,
            "persona_id": self.persona_id,
            "trace_summary": self.trace_summary,
            "trace_available": self.trace_available,
            "ux_plan": self.ux_plan,
            "message_payload": self.message_payload,
            "orchestration_id": self.orchestration_id,
            "delivery_id": self.delivery_id,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> DeliveryContent:
        return cls(
            text=str(payload.get("text") or ""),
            attachments=tuple(dict(a) for a in (payload.get("attachments") or ())),
            formatting=payload.get("formatting") or "markdown",
            turn_id=payload.get("turn_id"),
            message_id=payload.get("message_id"),
            message_kind=payload.get("message_kind"),
            persona_id=payload.get("persona_id"),
            trace_summary=payload.get("trace_summary"),
            trace_available=bool(payload.get("trace_available")),
            ux_plan=payload.get("ux_plan"),
            message_payload=payload.get("message_payload"),
            orchestration_id=payload.get("orchestration_id"),
            delivery_id=payload.get("delivery_id"),
        )


__all__ = ["DeliveryChunk", "DeliveryContent", "DeliveryReceipt"]
