"""Resolve pending ask responses during chat ingress."""

from __future__ import annotations

import time
from typing import Any

from ..core.logger import get_logger
from ..events.recall_feedback import (
    RecallFeedbackRequest,
)
from ..events.user_message_dispatch import (
    ASK_RESPONSE_ATTACHMENTS_UNSUPPORTED,
    ASK_RESPONSE_OPTION_REQUIRED,
    ASK_RESPONSE_RESOLVE_FAILED,
    RECALL_FEEDBACK_PENDING_ASK,
    MessageDispatchOutcome,
)
from ..i18n import t
from .ingress_models import (
    _ValidatedUserMessage,
)

logger = get_logger(__name__)


def resolve_control_session_store():
    """Resolve the control session store lazily to avoid startup cycles."""

    from ..control.provider import resolve_control_session_store as _resolve_control_session_store

    return _resolve_control_session_store()


def resolve_control_interaction_broker():
    """Resolve the control interaction broker lazily to avoid startup cycles."""

    from ..control.provider import (
        resolve_control_interaction_broker as _resolve_control_interaction_broker,
    )

    return _resolve_control_interaction_broker()


async def _resolve_new_turn_pending_interaction(
    *,
    user_id: str,
    validated: _ValidatedUserMessage,
    metadata: dict[str, Any] | None,
) -> MessageDispatchOutcome | None:
    recall_feedback = RecallFeedbackRequest.from_value((metadata or {}).get("recall_feedback"))
    reply_feedback = (metadata or {}).get("reply_feedback_scope") is not None
    if recall_feedback is not None or reply_feedback:
        ask_state = _active_pending_ask_state(validated.session_id)
        if ask_state is not None:
            return MessageDispatchOutcome(
                success=False,
                user_id=user_id,
                session_id=validated.session_id,
                handled_as="reply_feedback" if reply_feedback else "recall_feedback",
                ask_request_id=ask_state.request_id,
                error_code="REPLY_FEEDBACK_PENDING_ASK" if reply_feedback else RECALL_FEEDBACK_PENDING_ASK,
                error_message=t(
                    "chat.dispatch.errors.feedback_pending_ask" if reply_feedback
                    else "chat.dispatch.errors.recall_feedback_pending_ask",
                    fallback="Answer the current question before rechecking an earlier reply.",
                ),
            )
        # Never reinterpret feedback as an answer to an ask that just arrived.
        return None
    return await _resolve_pending_ask_response(
        user_id=user_id,
        session_id=validated.session_id,
        answer=validated.message.strip(),
        has_attachments=bool(validated.attachments),
    )


async def _resolve_pending_ask_response(
    *,
    user_id: str,
    session_id: str,
    answer: str,
    has_attachments: bool = False,
) -> MessageDispatchOutcome | None:
    if not answer:
        return None
    ask_state = _active_pending_ask_state(session_id)
    if ask_state is None:
        return None

    if has_attachments:
        return _ask_response_attachments_unsupported(user_id, session_id, ask_state.request_id)
    options = tuple(
        option
        for option in (
            str(item or "").strip()
            for item in getattr(ask_state, "options", ())
        )
        if option
    )
    if getattr(ask_state, "allow_free_text", True) is False and answer not in options:
        return _ask_response_option_required(
            user_id,
            session_id,
            ask_state.request_id,
        )

    try:
        broker = resolve_control_interaction_broker()
    except RuntimeError:
        return _ask_response_resolve_failed(user_id, session_id, ask_state.request_id)

    resolved = await broker.resolve(
        interaction_id=ask_state.request_id,
        kind="ask",
        response=answer,
    )
    if not resolved:
        return _ask_response_resolve_failed(user_id, session_id, ask_state.request_id)

    return _ask_response_success(user_id, session_id, ask_state.request_id)


def _lookup_pending_ask_state(session_id: str) -> Any | None:
    try:
        store = resolve_control_session_store()
        return store.ask_state(session_id)
    except RuntimeError:
        return None
    except Exception:
        logger.debug(
            "message_dispatch.ask_state_lookup_failed", session_id=session_id, exc_info=True
        )
        return None


def _active_pending_ask_state(session_id: str) -> Any | None:
    ask_state = _lookup_pending_ask_state(session_id)
    if ask_state is None or ask_state.status != "pending":
        return None
    if ask_state.expires_at is not None and ask_state.expires_at <= time.time():
        return None
    return ask_state


def _ask_response_attachments_unsupported(
    user_id: str,
    session_id: str,
    ask_request_id: str,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=user_id,
        session_id=session_id,
        handled_as="ask_response",
        ask_request_id=ask_request_id,
        error_code=ASK_RESPONSE_ATTACHMENTS_UNSUPPORTED,
        error_message=t(
            "chat.dispatch.errors.ask_response_attachments_unsupported",
            fallback="Attachments cannot be used as an answer to this question. Please send a text answer only.",
        ),
    )


def _ask_response_resolve_failed(
    user_id: str,
    session_id: str,
    ask_request_id: str,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=user_id,
        session_id=session_id,
        handled_as="ask_response",
        ask_request_id=ask_request_id,
        error_code=ASK_RESPONSE_RESOLVE_FAILED,
        error_message=t(
            "chat.dispatch.errors.ask_response_resolve_failed",
            fallback="The question is no longer waiting for an answer.",
        ),
    )


def _ask_response_option_required(
    user_id: str,
    session_id: str,
    ask_request_id: str,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=user_id,
        session_id=session_id,
        handled_as="ask_response",
        ask_request_id=ask_request_id,
        error_code=ASK_RESPONSE_OPTION_REQUIRED,
        error_message=t(
            "chat.dispatch.errors.ask_response_option_required",
            fallback="Choose one of the available answers.",
        ),
    )


def _ask_response_success(
    user_id: str,
    session_id: str,
    ask_request_id: str,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=True,
        user_id=user_id,
        session_id=session_id,
        handled_as="ask_response",
        ask_request_id=ask_request_id,
    )
