"""Shared chat read DTOs and outcomes used by API and domain services."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat_reads import (
    ChatAttachmentLocation as ChatAttachmentLocation,
    ChatMessageSearchHit as ChatMessageSearchHit,
    ChatSessionSummary as ChatSessionSummary,
    ChatSessionRenameResult as ChatSessionRenameResult,
    SessionWorkspaceUpdateResult as SessionWorkspaceUpdateResult,
    ChatMessageSourceIdentity as ChatMessageSourceIdentity,
    ChatDisplayMessage as ChatDisplayMessage,
    _format_prompt_attachment_references as _format_prompt_attachment_references,
    InvalidPageCursor as InvalidPageCursor,
    StalePageCursor as StalePageCursor,
)


def assistant_delivery_state(status: str, delivery: object, reason: object) -> str:
    """Project the host receipt for chat storage and trace readers."""
    if status in {"cancelled", "retracted", "detached", "suspended"}:
        return status
    if delivery == "uncertain" or reason in ("uncertain_effect", "unverified_effect", "shell_job_pending"):
        return "uncertain"
    if status != "completed":
        return status
    if delivery == "completed":
        return "completed"
    if delivery == "partial":
        return "partial"
    return "blocked"
