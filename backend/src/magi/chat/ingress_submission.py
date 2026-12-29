"""User message submission, attachment preparation and input validation."""

from __future__ import annotations

from typing import Any

from magi.core.chat_assets.mutations import run_chat_asset_mutation
from magi.core.chat_assets.paths import normalize_chat_asset_component

from ..events.user_message_dispatch import (
    EMPTY_TURN,
    MALFORMED_ATTACHMENTS,
    SESSION_ID_REQUIRED,
    MessageDispatchOutcome,
)
from ..i18n import t
from .attachment_ingestion import LocalChatAttachmentIngestionService
from .ingress_models import (
    _UserMessageSubmission,
    _ValidatedUserMessage,
)

_REASONING_PREFERENCES = frozenset({"auto", "fast", "deep"})


def _validate_user_message_input(
    *,
    user_id: str,
    session_id: str | None,
    message: str,
    attachments: list[dict[str, Any]] | None,
) -> tuple[_ValidatedUserMessage | None, MessageDispatchOutcome | None]:
    resolved_session_id = str(session_id or "").strip()
    if not resolved_session_id:
        return None, MessageDispatchOutcome(
            success=False,
            user_id=user_id,
            error_code=SESSION_ID_REQUIRED,
            error_message=t(
                "chat.dispatch.errors.session_id_required",
                fallback="Session ID is required.",
            ),
        )
    try:
        normalized_attachments = _normalize_attachments(attachments)
    except ValueError as exc:
        return None, MessageDispatchOutcome(
            success=False,
            user_id=user_id,
            session_id=resolved_session_id,
            error_code=MALFORMED_ATTACHMENTS,
            error_message=str(exc),
        )
    normalized_message = str(message or "")
    if not normalized_message.strip() and not normalized_attachments:
        return None, _empty_turn_outcome(user_id, resolved_session_id)
    return (
        _ValidatedUserMessage(
            session_id=resolved_session_id,
            message=normalized_message,
            attachments=normalized_attachments,
        ),
        None,
    )


def _empty_turn_outcome(
    user_id: str, session_id: str, turn_id: str | None = None
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        error_code=EMPTY_TURN,
        error_message=t(
            "chat.dispatch.errors.empty_turn",
            fallback="Message text or attachments are required.",
        ),
    )


async def _apply_user_prompt_submit_hook(
    submission: _UserMessageSubmission,
) -> MessageDispatchOutcome | None:
    from magi_plugin_sdk.hooks import HookEventType, HookOutcome
    from ..hooks.dispatch import dispatch_hook

    submit_decision = await dispatch_hook(
        HookEventType.USER_PROMPT_SUBMIT,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        user_id=submission.user_id,
        workspace=submission.workspace_path,
        user_message=submission.message,
        extra={
            "source": submission.source,
            "has_attachments": bool(submission.attachments),
            "reply_to_message_id": submission.reply_to_message_id,
        },
    )
    if submit_decision.outcome == HookOutcome.DENY:
        return MessageDispatchOutcome(
            success=False,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            error_code="HOOK_DENIED",
            error_message=submit_decision.reason or "User prompt rejected by hook",
        )
    if submit_decision.outcome == HookOutcome.MODIFY:
        if submission.metadata.get("reply_feedback_scope") and submit_decision.modified_user_message not in (
            None, submission.message,
        ):
            return MessageDispatchOutcome(
                success=False, user_id=submission.user_id, session_id=submission.session_id,
                turn_id=submission.turn_id, error_code="HOOK_DENIED",
                error_message=t("chat.dispatch.errors.reply_feedback_modified"),
            )
        return _apply_modified_user_message(submission, submit_decision.modified_user_message)
    if submit_decision.outcome == HookOutcome.INJECT_CONTEXT and submit_decision.additional_context:
        submission.metadata.setdefault("hook_injected_context", submit_decision.additional_context)
    return None


def _apply_modified_user_message(
    submission: _UserMessageSubmission,
    modified_message: str | None,
) -> MessageDispatchOutcome | None:
    if modified_message is None:
        return None
    submission.message = modified_message
    if not submission.message.strip() and not submission.attachments:
        return _empty_turn_outcome(
            submission.user_id,
            submission.session_id,
            submission.turn_id,
        )
    return None


def _normalize_attachments(attachments: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if attachments is None:
        return []
    if not isinstance(attachments, list):
        raise ValueError(
            t(
                "chat.dispatch.errors.attachments_must_be_list",
                fallback="Attachments must be a list.",
            )
        )
    normalized: list[dict[str, Any]] = []
    for item in attachments:
        if not isinstance(item, dict):
            raise ValueError(
                t(
                    "chat.dispatch.errors.attachment_must_be_object",
                    fallback="Each attachment must be an object.",
                )
            )
        normalized_item = dict(item)
        attachment_kind = str(normalized_item.get("kind") or "").strip()
        if not attachment_kind:
            raise ValueError(
                t(
                    "chat.dispatch.errors.attachment_kind_required",
                    fallback="Each attachment must include a kind.",
                )
            )
        normalized_item["kind"] = attachment_kind
        if attachment_kind != "mcp_resource":
            try:
                normalized_item["attachment_id"] = normalize_chat_asset_component(
                    normalized_item.get("attachment_id"),
                    label="attachment_id",
                )
            except ValueError as exc:
                raise ValueError(
                    t(
                        "chat.dispatch.errors.attachment_id_invalid",
                        fallback=(
                            "Each attachment must include a valid attachment ID."
                        ),
                    )
                ) from exc
        normalized.append(normalized_item)
    return normalized


async def _prepare_runtime_attachments(
    *,
    session_id: str,
    turn_id: str,
    attachments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not attachments:
        return []
    ingestion_service = LocalChatAttachmentIngestionService()
    return await run_chat_asset_mutation(
        _prepare_runtime_attachments_sync,
        ingestion_service,
        session_id,
        turn_id,
        attachments,
    )


def _prepare_runtime_attachments_sync(
    ingestion_service: LocalChatAttachmentIngestionService,
    session_id: str,
    turn_id: str,
    attachments: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    for attachment in attachments:
        prepared.append(
            ingestion_service.prepare_runtime_attachment(
                session_id=session_id,
                turn_id=turn_id,
                attachment=attachment,
            )
        )
    return prepared
