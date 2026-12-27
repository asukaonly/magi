"""Persist dispatch stages and hand accepted user turns to the runtime."""

from __future__ import annotations

import time
from typing import Any

from magi.chat.provider import get_chat_message_notifier

from ..core.logger import get_logger
from ..events.contracts import UserMessageCommand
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
    RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED,
    MessageDispatchOutcome,
)
from ..i18n import t
from .contracts import (
    CHAT_DELIVERY_STATE_ADMITTED,
    CHAT_DELIVERY_STATE_QUEUED,
    CHAT_DELIVERY_STATE_TERMINAL,
)
from .first_context_projection import (
    GUIDED_PROJECTION_TIMEOUT_SECONDS,
    extract_chat_projection_metadata,
    wait_for_chat_memory_projection,
)
from .ingress_models import (
    _PersistedUserTurn,
    _UserMessageSubmission,
)
from .provider import get_chat_projector

logger = get_logger(__name__)


async def _mark_delivery_stage(
    chat_store: Any,
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
    *,
    stage: str,
) -> MessageDispatchOutcome | None:
    try:
        if stage == "projection":
            await chat_store.mark_user_turn_projection_completed(
                turn_id=submission.turn_id,
                updated_at_ms=int(time.time() * 1000),
            )
        else:
            raise ValueError(f"Unsupported delivery stage: {stage}")
    except Exception as exc:
        logger.warning(
            "Failed to persist user-message delivery stage %s for turn %s: %s",
            stage,
            submission.turn_id,
            exc,
        )
        return MessageDispatchOutcome(
            success=False,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            message_id=persisted.created_turn.message_id,
            error_code=CHAT_STORE_PERSIST_FAILED,
            error_message=t(
                "chat.dispatch.errors.persist_failed",
                fallback="Chat turn persistence failed",
            ),
        )
    return None


async def _mark_runtime_delivery_queued(
    chat_store: Any,
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
    *,
    command_id: int,
) -> MessageDispatchOutcome | None:
    """Attach one runtime command without losing a faster agent admission."""

    try:
        changed = await chat_store.mark_user_turn_delivery_queued(
            turn_id=submission.turn_id,
            delivery_attempt_no=persisted.delivery_attempt_no,
            command_id=command_id,
            updated_at_ms=int(time.time() * 1000),
        )
        if changed:
            persisted.delivery_state = CHAT_DELIVERY_STATE_QUEUED
            persisted.current_command_id = command_id
            return None
        current = await chat_store.get_user_turn_delivery(
            turn_id=submission.turn_id,
        )
    except Exception as exc:
        logger.warning(
            "Failed to persist runtime delivery command for turn %s: %s",
            submission.turn_id,
            exc,
        )
        try:
            current = await chat_store.get_user_turn_delivery(
                turn_id=submission.turn_id,
            )
        except Exception:
            current = None

    if (
        current is not None
        and int(current.delivery_attempt_no) == persisted.delivery_attempt_no
        and int(current.current_command_id or 0) == command_id
        and str(current.delivery_state)
        in {
            CHAT_DELIVERY_STATE_QUEUED,
            CHAT_DELIVERY_STATE_ADMITTED,
            CHAT_DELIVERY_STATE_TERMINAL,
        }
    ):
        persisted.delivery_state = str(current.delivery_state)
        persisted.current_command_id = command_id
        return None
    return _delivery_state_failed_outcome(submission, persisted)


def _delivery_state_failed_outcome(
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=submission.user_id,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        message_id=persisted.created_turn.message_id,
        error_code=CHAT_STORE_PERSIST_FAILED,
        error_message=t(
            "chat.dispatch.errors.persist_failed",
            fallback="Chat turn persistence failed",
        ),
    )


async def _project_user_message(
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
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
            message_id=persisted.created_turn.message_id,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            content=submission.message,
            created_at_ms=persisted.created_at_ms,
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
                message_id=persisted.created_turn.message_id,
                user_id=submission.user_id, session_id=submission.session_id,
                turn_id=submission.turn_id, accepted_at=persisted.created_at_ms / 1000.0,
                timeout_seconds=GUIDED_PROJECTION_TIMEOUT_SECONDS,
            )
            if not confirmed:
                return False, _chat_projection_failed_outcome(submission, persisted)
        else:
            confirmed = await wait_for_chat_memory_projection(
                message_id=persisted.created_turn.message_id,
                user_id=submission.user_id, session_id=submission.session_id,
                turn_id=submission.turn_id, accepted_at=persisted.created_at_ms / 1000.0,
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
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=submission.user_id,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        message_id=persisted.created_turn.message_id,
        error_code=CHAT_PROJECTION_FAILED,
        error_message=t(
            "chat.dispatch.errors.projection_failed",
            fallback="The message was saved, but memory projection failed. Please retry.",
        ),
    )


async def _enqueue_runtime_user_message(
    runtime_command_queue: Any,
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
) -> tuple[int | None, MessageDispatchOutcome | None]:
    try:
        command_id = await runtime_command_queue.enqueue_user_message(
            UserMessageCommand(
                source=submission.source,
                user_id=submission.user_id,
                session_id=submission.session_id,
                turn_id=submission.turn_id,
                message=submission.message,
                attachments=submission.attachments,
                workspace_path=submission.workspace_path,
                runtime_namespace=submission.runtime_namespace,
                metadata=submission.metadata,
                created_at=persisted.created_at,
                correlation_id=f"user_message:{persisted.created_turn.message_id}",
                delivery_attempt_no=persisted.delivery_attempt_no,
            )
        )
    except Exception:
        return (
            None,
            MessageDispatchOutcome(
                success=False,
                user_id=submission.user_id,
                session_id=submission.session_id,
                turn_id=submission.turn_id,
                error_code=RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED,
                error_message=t(
                    "chat.dispatch.errors.enqueue_failed",
                    fallback="Runtime command enqueue failed",
                ),
            ),
        )
    return int(command_id), None


async def _build_successful_dispatch_outcome(
    runtime_command_queue: Any,
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
) -> MessageDispatchOutcome:
    stats = await runtime_command_queue.get_stats()
    queue_size = stats.get("pending_count") if isinstance(stats, dict) else None
    # Upserts are intentionally repeated on a successful idempotent retry. A
    # previous attempt may have committed the transcript before projection or
    # runtime enqueue failed, in which case no notification was sent yet.
    await get_chat_message_notifier().broadcast_chat_message_upsert(
        user_id=submission.user_id,
        session_id=submission.session_id,
        message_id=persisted.created_turn.message_id,
    )
    return MessageDispatchOutcome(
        success=True,
        user_id=submission.user_id,
        session_id=submission.session_id,
        turn_id=submission.turn_id,
        message_id=persisted.created_turn.message_id,
        queue_size=int(queue_size) if isinstance(queue_size, int) else None,
    )


async def _mark_first_context_bootstrap_started(
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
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
            persona_id=str(getattr(persisted.created_turn, "persona_id", "") or "").strip(),
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            message_id=persisted.created_turn.message_id,
        )
    except Exception as exc:
        logger.warning("Failed to mark first-context bootstrap as started: %s", exc)
        return MessageDispatchOutcome(
            success=False,
            user_id=submission.user_id,
            session_id=submission.session_id,
            turn_id=submission.turn_id,
            message_id=persisted.created_turn.message_id,
            error_code=BOOTSTRAP_STATE_UPDATE_FAILED,
            error_message=t(
                "chat.dispatch.errors.bootstrap_state_update_failed",
                fallback="The first conversation was saved, but onboarding state could not be updated. Please retry.",
            ),
        )
    return None
