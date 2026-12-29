"""Persist dispatch stages and hand accepted user turns to the runtime."""

from __future__ import annotations

import time

from magi.chat.provider import get_chat_message_notifier

from ..core.logger import get_logger
from ..events.explicit_memory import explicit_memory_request
from ..events.first_context import (
    FIRST_CONTEXT_STORY_INTERACTION_KIND,
)
from ..events.recall_feedback import (
    RECALL_FEEDBACK_INTERACTION_KIND,
    RecallFeedbackRequest,
)
from ..events.user_message_dispatch import (
    BOOTSTRAP_STATE_UPDATE_FAILED,
    CHAT_PROJECTION_FAILED,
    CHAT_STORE_PERSIST_FAILED,
    MessageDispatchOutcome,
)
from ..i18n import t
from .contracts import CreateUserTurnResult
from .ingress_models import ChatIngressQueue
from .first_context_projection import (
    GUIDED_PROJECTION_TIMEOUT_SECONDS,
    extract_chat_projection_metadata,
    wait_for_chat_memory_projection,
)
from .ports import ChatRepository
from .user_turn_delivery.envelope import UserTurnRuntimeEnvelope
from .provider import get_chat_projector

logger = get_logger(__name__)


async def _mark_projection_completed(
    chat_store: ChatRepository,
    submission: UserTurnRuntimeEnvelope,
    persisted: CreateUserTurnResult,
) -> MessageDispatchOutcome | None:
    try:
        await chat_store.mark_user_turn_projection_completed(
            turn_id=submission.turn_id, updated_at_ms=int(time.time() * 1000),
        )
    except Exception as exc:
        logger.warning("Failed to mark user-message projection complete for turn %s: %s", submission.turn_id, exc)
        return MessageDispatchOutcome(
            success=False,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            message_id=persisted.message.message_id,
            error_code=CHAT_STORE_PERSIST_FAILED,
            error_message=t(
                "chat.dispatch.errors.persist_failed",
                fallback="Chat turn persistence failed",
            ),
        )
    return None


def _delivery_state_failed_outcome(
    submission: UserTurnRuntimeEnvelope,
    persisted: CreateUserTurnResult,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=submission.user_id,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        message_id=persisted.message.message_id,
        error_code=CHAT_STORE_PERSIST_FAILED,
        error_message=t(
            "chat.dispatch.errors.persist_failed",
            fallback="Chat turn persistence failed",
        ),
    )


async def _project_user_message(
    submission: UserTurnRuntimeEnvelope,
    persisted: CreateUserTurnResult,
) -> tuple[bool, MessageDispatchOutcome | None]:
    if not submission.message.strip():
        return True, None
    recall_feedback = RecallFeedbackRequest.from_value(submission.metadata.get("recall_feedback"))
    try:
        chat_projector = get_chat_projector()
    except RuntimeError as exc:
        logger.warning("Chat projector is unavailable: %s", exc)
        if submission.interaction_kind == FIRST_CONTEXT_STORY_INTERACTION_KIND:
            return False, _chat_projection_failed_outcome(submission, persisted)
        return False, None
    try:
        await chat_projector.project_user_message(
            message_id=persisted.message.message_id,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            content=submission.message,
            created_at_ms=persisted.message.created_at_ms,
            interaction_kind=(
                RECALL_FEEDBACK_INTERACTION_KIND
                if recall_feedback is not None
                else submission.interaction_kind
            ),
            standalone_text=not (submission.attachments or submission.metadata.get("skill_invocation")),
            metadata=extract_chat_projection_metadata(submission.metadata),
        )
        if submission.interaction_kind == FIRST_CONTEXT_STORY_INTERACTION_KIND:
            confirmed = await wait_for_chat_memory_projection(
                message_id=persisted.message.message_id,
                user_id=submission.user_id, session_id=submission.session_id,
                turn_id=submission.turn_id, accepted_at=persisted.message.created_at_ms / 1000.0,
                timeout_seconds=GUIDED_PROJECTION_TIMEOUT_SECONDS,
            )
            if not confirmed:
                return False, _chat_projection_failed_outcome(submission, persisted)
        else:
            confirmed = await wait_for_chat_memory_projection(
                message_id=persisted.message.message_id,
                user_id=submission.user_id, session_id=submission.session_id,
                turn_id=submission.turn_id, accepted_at=persisted.message.created_at_ms / 1000.0,
                timeout_seconds=(
                    None if explicit_memory_request(submission.message) is not None else 0.0
                ),
            )
        return confirmed, None
    except Exception as exc:
        logger.warning("Failed to project chat user message into L1: %s", exc)
        if submission.interaction_kind == FIRST_CONTEXT_STORY_INTERACTION_KIND:
            return False, _chat_projection_failed_outcome(submission, persisted)
    return False, None


def _chat_projection_failed_outcome(
    submission: UserTurnRuntimeEnvelope,
    persisted: CreateUserTurnResult,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=submission.user_id,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        message_id=persisted.message.message_id,
        error_code=CHAT_PROJECTION_FAILED,
        error_message=t(
            "chat.dispatch.errors.projection_failed",
            fallback="The message was saved, but memory projection failed. Please retry.",
        ),
    )


async def _build_successful_dispatch_outcome(
    runtime_command_queue: ChatIngressQueue,
    submission: UserTurnRuntimeEnvelope,
    persisted: CreateUserTurnResult,
) -> MessageDispatchOutcome:
    stats = await runtime_command_queue.get_stats()
    queue_size = stats.get("pending_count")
    # Upserts are intentionally repeated on a successful idempotent retry. A
    # previous attempt may have committed the transcript before projection or
    # runtime enqueue failed, in which case no notification was sent yet.
    await get_chat_message_notifier().broadcast_chat_message_upsert(
        user_id=submission.user_id,
        session_id=submission.session_id,
        message_id=persisted.message.message_id,
    )
    return MessageDispatchOutcome(
        success=True,
        user_id=submission.user_id,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        message_id=persisted.message.message_id,
        queue_size=queue_size,
    )


async def _mark_first_context_bootstrap_started(
    submission: UserTurnRuntimeEnvelope,
    persisted: CreateUserTurnResult,
) -> MessageDispatchOutcome | None:
    if submission.interaction_kind != FIRST_CONTEXT_STORY_INTERACTION_KIND:
        return None
    try:
        from ..personality.active_persona import get_current_personality
        from ..personality.bootstrap_service import (
            BootstrapDialogueService,
            get_shared_growth_engine,
        )

        persona_name = str(get_current_personality() or "").strip()
        if not persona_name:
            raise RuntimeError("First-context turn could not resolve the active persona")
        service = BootstrapDialogueService(
            growth_engine=await get_shared_growth_engine(),
        )
        await service.mark_bootstrap_started(
            persona_name=persona_name,
            persona_id=str(persisted.message.persona_id or "").strip(),
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            message_id=persisted.message.message_id,
        )
    except Exception as exc:
        logger.warning("Failed to mark first-context bootstrap as started: %s", exc)
        return MessageDispatchOutcome(
            success=False,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            message_id=persisted.message.message_id,
            error_code=BOOTSTRAP_STATE_UPDATE_FAILED,
            error_message=t(
                "chat.dispatch.errors.bootstrap_state_update_failed",
                fallback="The first conversation was saved, but onboarding state could not be updated. Please retry.",
            ),
        )
    return None
