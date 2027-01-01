"""Restrict chat learning at projection and when reading persisted evidence."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..events.explicit_memory import declines_learning
from ..events.reply_feedback import (
    MAX_FEEDBACK_LENGTH,
    REPLY_FEEDBACK_FIELDS,
    REPLY_FEEDBACK_SCOPES,
    is_local_reply_critique,
)

LOCAL_FEEDBACK_REASON = "user_local_reply_feedback"


def chat_learning_scope(metadata: Mapping[str, Any] | None) -> str | None:
    """Treat an incomplete receipt as local feedback, never as ordinary testimony."""
    if metadata and metadata.get("learning_declined") is True:
        return "turn"
    if not metadata or not any(key in metadata for key in REPLY_FEEDBACK_FIELDS):
        return None
    scope = metadata.get("reply_feedback_scope")
    if not isinstance(scope, str) or scope not in REPLY_FEEDBACK_SCOPES or not all(
        isinstance(metadata.get(key), str) and metadata[key].strip() for key in REPLY_FEEDBACK_FIELDS
    ):
        return "turn"
    return scope


def chat_learning_metadata(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Keep refusal independent of feedback, even on an otherwise scoped message."""
    text = str(payload.get("content") or "")
    if declines_learning(text):
        return {"learning_declined": True}
    scope = chat_learning_scope(payload)
    if scope is None:
        if payload.get("interaction_kind") or payload.get("explicit_memory") is True:
            return None
        return {"reply_feedback_scope": "turn"} if is_local_reply_critique(text) else None
    if not text.strip() or len(text) > MAX_FEEDBACK_LENGTH or payload.get("interaction_kind"):
        return {"reply_feedback_scope": "turn"}
    return {
        **{key: payload[key] for key in REPLY_FEEDBACK_FIELDS if isinstance(payload.get(key), str)},
        "reply_feedback_scope": scope,
    }
