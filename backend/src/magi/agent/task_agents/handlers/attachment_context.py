"""Helpers for resolving chat attachment context for a turn."""
from __future__ import annotations

from typing import Any

from ....agent.execution.attachment_resolver import AttachmentResolverPort
from .contracts import ChatRuntimeContext


def _is_image(attachment: dict[str, Any]) -> bool:
    return (
        str(attachment.get("kind") or "").strip().lower() == "image"
        or str(attachment.get("mime_type") or "").strip().lower().startswith("image/")
    )


def resolve_effective_turn_attachments(
    context: ChatRuntimeContext,
    *,
    resolver: AttachmentResolverPort,
) -> list[dict[str, Any]]:
    """Return attachments directly on the current turn plus explicit reply-target attachments.

    ``resolver`` resolves managed payloads for explicit reply-target
    attachments. Chat injects a chat-backed resolver; non-chat callers inject
    ``NullAttachmentResolver`` (which resolves nothing).
    """

    allow_images = context.allow_media_grounding_for_conversation and context.core_model_supports_vision
    attachments: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def append_items(items: Any, *, resolve_managed_payload: bool = False) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            if not allow_images and _is_image(item):
                continue
            normalized = dict(item)
            if resolve_managed_payload:
                normalized = _resolve_managed_attachment_payload(
                    context,
                    normalized,
                    resolver=resolver,
                )
                # A compact reply reference may only acquire its kind on resolution.
                if not allow_images and _is_image(normalized):
                    continue
            attachment_id = str(normalized.get("attachment_id") or "").strip()
            if attachment_id:
                if attachment_id in seen_ids:
                    continue
                seen_ids.add(attachment_id)
            attachments.append(normalized)

    if payload := context.user_payload:
        append_items(payload.attachments)

    reply_context = context.reply_context
    if reply_context and reply_context.is_explicit_reply:
        structured_payload = reply_context.structured_payload
        if isinstance(structured_payload, dict):
            append_items(structured_payload.get("attachments"), resolve_managed_payload=True)

    return attachments


def _resolve_managed_attachment_payload(
    context: ChatRuntimeContext,
    attachment: dict[str, Any],
    *,
    resolver: AttachmentResolverPort,
) -> dict[str, Any]:
    attachment_id = str(attachment.get("attachment_id") or "").strip()
    if not attachment_id:
        return attachment
    user_id = context.user_id.strip()
    session_id = context.session_id.strip()
    if not user_id or not session_id:
        return attachment
    try:
        resolved = resolver.get_attachment_payload(user_id, session_id, attachment_id)
    except (RuntimeError, ValueError):
        return attachment
    if not isinstance(resolved, dict):
        return attachment
    merged = dict(resolved)
    for key, value in attachment.items():
        if value is not None:
            merged.setdefault(key, value)
    return merged
