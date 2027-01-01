"""Keep a chat reply evaluation within its admitted learning scope."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..events.reply_feedback import (
    MAX_FEEDBACK_LENGTH,
    REPLY_FEEDBACK_FIELDS,
    REPLY_FEEDBACK_SCOPES,
    excludes_durable_feedback,
    is_local_reply_critique,
)

LOCAL_FEEDBACK_REASON = "user_local_reply_feedback"


def feedback_scope(metadata: Mapping[str, Any] | None) -> str | None:
    """Treat an incomplete receipt as local feedback, never as ordinary testimony."""
    if not metadata or not any(key in metadata for key in REPLY_FEEDBACK_FIELDS):
        return None
    scope = metadata.get("reply_feedback_scope")
    if not isinstance(scope, str) or scope not in REPLY_FEEDBACK_SCOPES or not all(
        isinstance(metadata.get(key), str) and metadata[key].strip() for key in REPLY_FEEDBACK_FIELDS
    ):
        return "turn"
    return scope


def chat_feedback_metadata(payload: Mapping[str, Any]) -> dict[str, str] | None:
    """Retain identifiers only. A native one-off critique never authorizes learning."""
    scope = feedback_scope(payload)
    text = str(payload.get("content") or "")
    if scope is None:
        if payload.get("interaction_kind") or payload.get("explicit_memory") is True:
            return None
        return {"reply_feedback_scope": "turn"} if is_local_reply_critique(text) else None
    if not text.strip() or len(text) > MAX_FEEDBACK_LENGTH or payload.get("interaction_kind"):
        return {"reply_feedback_scope": "turn"}
    if scope == "relationship" and excludes_durable_feedback(text):
        scope = "turn"
    return {
        **{key: payload[key] for key in REPLY_FEEDBACK_FIELDS if isinstance(payload.get(key), str)},
        "reply_feedback_scope": scope,
    }
