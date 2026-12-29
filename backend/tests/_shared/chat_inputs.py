"""Produce complete accepted inputs for storage and recovery tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

from magi.chat.ingress_receipts import _build_request_fingerprint
from magi.core.runtime_namespace import DEFAULT_RUNTIME_NAMESPACE
from magi.chat.user_turn_delivery.envelope import UserTurnRuntimeEnvelope
from magi_plugin_sdk.storage_models.chat import CreateUserTurnResult

if TYPE_CHECKING:
    from magi.chat.ports import ChatRepository


def delivery_envelope(
    user_id: str, session_id: str, turn_id: str, message: str, *,
    source: str = "api", metadata: dict[str, object] | None = None,
    attachments: list[dict[str, object]] | None = None, workspace_path: str | None = None,
    reply_to_message_id: str | None = None,
) -> dict[str, object]:
    """Use the production payload contract for test inputs that survive restart."""
    return UserTurnRuntimeEnvelope(
        source=source, user_id=user_id, session_id=session_id, turn_id=turn_id,
        message=message, attachments=attachments or [], metadata=metadata or {},
        reply_to_message_id=reply_to_message_id, runtime_namespace=DEFAULT_RUNTIME_NAMESPACE,
        workspace_path=workspace_path,
    ).model_dump(mode="json")


async def accept_chat_input(
    store: ChatRepository,
    *,
    session_id: str,
    user_id: str,
    turn_id: str,
    message_text: str,
    created_at_ms: int,
    attachment_payloads: list[dict[str, object]] | None = None,
    message_payload: dict[str, object] | None = None,
    reply_to_message_id: str | None = None,
    persona_id: str | None = None,
) -> CreateUserTurnResult:
    """Seed a queued turn through the real idempotent writer, without a run."""
    envelope = delivery_envelope(
        user_id, session_id, turn_id, message_text,
        reply_to_message_id=reply_to_message_id, attachments=attachment_payloads,
    )
    return await store.create_user_turn_once(
        session_id=session_id, user_id=user_id, turn_id=turn_id,
        message_text=message_text, created_at_ms=created_at_ms, persona_id=persona_id,
        attachment_payloads=attachment_payloads, message_payload=message_payload,
        reply_to_message_id=reply_to_message_id, runtime_envelope=envelope,
        request_fingerprint=_build_request_fingerprint(envelope),
    )
