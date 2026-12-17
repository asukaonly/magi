"""Persistence helpers for persona bootstrap chat messages."""

from __future__ import annotations

from magi.api.runtime_dependencies import require_chat_surface_write_service


async def persist_bootstrap_assistant_message(
    *,
    session_id: str,
    user_id: str,
    turn_id: str,
    content: str,
) -> str | None:
    """Return the opening message ID, or None when the session has advanced."""
    message_id: object = await require_chat_surface_write_service().persist_bootstrap_assistant_message(
        session_id=session_id,
        user_id=user_id,
        turn_id=turn_id,
        content=content,
    )
    if message_id is None:
        return None
    if not isinstance(message_id, str) or not message_id.strip():
        raise RuntimeError("The opening write returned an invalid message ID")
    return message_id


__all__ = ["persist_bootstrap_assistant_message"]
