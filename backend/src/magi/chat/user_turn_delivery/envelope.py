"""Validate the same durable input before initial dispatch, retry and recovery."""

from __future__ import annotations

import json
from typing import Any

from magi_plugin_sdk.storage_models.chat_attachments import public_attachment_payloads
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from ...core.client_environment import ClientEnvironment
from ..contracts import ChatUserTurnDeliveryRecord


class InvalidUserTurnDeliveryEnvelopeError(ValueError):
    """Raised when a persisted runtime envelope cannot be replayed safely."""


class UserTurnRuntimeEnvelope(BaseModel):
    """The immutable replay input of an accepted chat turn."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    source: str
    user_id: str
    session_id: str
    turn_id: str
    message: str
    attachments: list[dict[str, Any]]
    metadata: dict[str, Any]
    runtime_namespace: str
    workspace_path: str | None = None
    interaction_kind: str | None = None
    reply_to_message_id: str | None = None
    client_environment: ClientEnvironment | None = None

    @field_validator("source", "user_id", "session_id", "turn_id", "runtime_namespace")
    @classmethod
    def _require_identity(cls, value: str) -> str:
        if not value or value.strip() != value:
            raise ValueError("Delivery identity fields must be nonempty and canonical")
        return value

    @classmethod
    def from_accepted_message(
        cls, raw: object, *, user_id: str, session_id: str, turn_id: str,
        message_text: str | None, message_payload_json: str, reply_to_message_id: str | None,
    ) -> UserTurnRuntimeEnvelope:
        """Only replay the text, reply target and public attachment identities that were accepted."""
        try:
            envelope: UserTurnRuntimeEnvelope = cls.model_validate(raw)
            payload = json.loads(message_payload_json)
        except (ValidationError, TypeError, ValueError) as exc:
            raise InvalidUserTurnDeliveryEnvelopeError("Invalid stored chat input") from exc
        if (
            (envelope.user_id, envelope.session_id, envelope.turn_id) != (user_id, session_id, turn_id)
            or envelope.message != message_text or envelope.reply_to_message_id != reply_to_message_id
            or not isinstance(payload, dict)
            or public_attachment_payloads(envelope.attachments) != payload.get("attachments", [])
            or not (envelope.message.strip() or envelope.attachments)
        ):
            raise InvalidUserTurnDeliveryEnvelopeError("Stored input does not match the accepted chat message")
        return envelope


def parse_user_turn_runtime_envelope(record: ChatUserTurnDeliveryRecord) -> UserTurnRuntimeEnvelope:
    """Resolve a queued or recoverable input against its owning durable message."""
    return UserTurnRuntimeEnvelope.from_accepted_message(
        record.runtime_envelope, user_id=record.user_id, session_id=record.session_id,
        turn_id=record.turn_id, message_text=record.message_text,
        message_payload_json=record.message_payload_json, reply_to_message_id=record.reply_to_message_id,
    )
