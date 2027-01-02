"""Restore accepted user submissions and preserve idempotent turn identity."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from ..core.runtime_namespace import DEFAULT_RUNTIME_NAMESPACE
from ..events.first_context import (
    FIRST_CONTEXT_METADATA_KEY,
    FIRST_CONTEXT_STORY_INTERACTION_KIND,
    controlled_first_context_metadata,
)
from ..events.reply_feedback import REPLY_FEEDBACK_FIELDS, REPLY_FEEDBACK_SCOPES
from ..events.recall_feedback import (
    RecallFeedbackRequest,
)
from ..events.user_message_dispatch import (
    CHAT_STORE_PERSIST_FAILED,
    CHAT_TURN_CONFLICT,
    MessageDispatchOutcome,
    NewTurnValidator,
)
from ..i18n import t
from ..core.reasoning import FixedReasoning
from .contracts import CreateUserTurnResult
from .errors import ChatTurnConflictError
from .ports import ChatRepository
from .user_turn_delivery.envelope import InvalidUserTurnDeliveryEnvelopeError, UserTurnRuntimeEnvelope
from .reply_feedback import resolve_feedback_target
from .ingress_models import (
    _AcceptedUserTurn,
    _UserMessageSubmission,
    _ValidatedUserMessage,
)
from .ingress_submission import (
    _REASONING_PREFERENCES,
)


def _build_incoming_request_fingerprint(
    *,
    source: str,
    user_id: str,
    validated: _ValidatedUserMessage,
    turn_id: str,
    reply_to_message_id: str | None,
    workspace_path: str | None,
    metadata: dict[str, Any] | None,
    runtime_namespace: str | None,
    interaction_kind: str | None,
    first_context: dict[str, Any] | None,
) -> str:
    """Fingerprint caller-owned input before hooks or attachment preparation."""
    controlled_metadata = controlled_first_context_metadata(
        interaction_kind=interaction_kind,
        first_context=first_context,
    )
    normalized_metadata = dict(metadata or {})
    normalized_metadata.pop("interaction_kind", None)
    normalized_metadata.pop(FIRST_CONTEXT_METADATA_KEY, None)
    normalized_context = controlled_metadata.get(FIRST_CONTEXT_METADATA_KEY)
    first_context_identity = None
    if isinstance(normalized_context, dict):
        first_context_identity = {"question_id": str(normalized_context.get("question_id") or "")}
    request_identity: dict[str, object] = {
        "source": str(source or "").strip() or "api",
        "user_id": user_id,
        "session_id": validated.session_id,
        "turn_id": turn_id,
        "message": validated.message,
        "attachments": [dict(item) for item in validated.attachments],
        "reply_to_message_id": str(reply_to_message_id or "").strip() or None,
        "workspace_path": str(workspace_path or "").strip() or None,
        "interaction_kind": (FIRST_CONTEXT_STORY_INTERACTION_KIND if controlled_metadata else None),
        "first_context": first_context_identity,
        "metadata": normalized_metadata,
        "runtime_namespace": (str(runtime_namespace or "").strip() or DEFAULT_RUNTIME_NAMESPACE),
    }
    return _build_request_fingerprint(request_identity)


async def _load_existing_user_turn(
    chat_store: ChatRepository,
    *,
    source: str,
    user_id: str,
    session_id: str,
    turn_id: str,
    runtime_namespace: str | None,
    request_fingerprint: str,
) -> _AcceptedUserTurn | MessageDispatchOutcome | None:
    try:
        result = await chat_store.load_user_turn_once(turn_id=turn_id, request_fingerprint=request_fingerprint)
        if result is None:
            return None
        return _accepted_turn(
            result, user_id=user_id, session_id=session_id, turn_id=turn_id,
            source=source.strip() or "api", runtime_namespace=(runtime_namespace or "").strip() or DEFAULT_RUNTIME_NAMESPACE,
        )
    except ChatTurnConflictError:
        return _turn_conflict_outcome(user_id=user_id, session_id=session_id, turn_id=turn_id)
    except Exception:
        return _persistence_failed(user_id=user_id, session_id=session_id, turn_id=turn_id)


def _accepted_turn(
    result: CreateUserTurnResult, *, user_id: str, session_id: str, turn_id: str,
    source: str, runtime_namespace: str,
) -> _AcceptedUserTurn:
    message = result.message
    if (
        (message.user_id, message.session_id, message.turn_id) != (user_id, session_id, turn_id)
        or message.role != "user" or message.message_kind != "user_text"
        or not message.message_id or message.created_at_ms <= 0
    ):
        raise InvalidUserTurnDeliveryEnvelopeError("Unexpected user message for chat input")
    envelope = UserTurnRuntimeEnvelope.from_accepted_message(
        result.runtime_envelope, user_id=user_id, session_id=session_id, turn_id=turn_id,
        message_text=message.content_text, message_payload_json=message.payload_json,
        reply_to_message_id=message.reply_to_message_id,
    )
    if (envelope.source, envelope.runtime_namespace) != (source, runtime_namespace):
        raise InvalidUserTurnDeliveryEnvelopeError("Unexpected origin for chat input")
    return _AcceptedUserTurn(envelope, result)


async def _persist_user_message_turn(
    chat_store: ChatRepository,
    submission: _UserMessageSubmission,
    *,
    validate_new_turn: NewTurnValidator | None = None,
) -> _AcceptedUserTurn | MessageDispatchOutcome:
    created_at_ms = int(time.time() * 1000)
    active_persona_id = await _resolve_active_persona_id()
    if validate_new_turn is not None:
        validate_new_turn(active_persona_id)
    submission.metadata.pop("feedback_target_message_id", None)
    submission.metadata.pop("feedback_target_turn_id", None)
    if submission.source != "api":
        submission.metadata.pop("reply_feedback_scope", None)
    recall_feedback = RecallFeedbackRequest.from_value(submission.metadata.get("recall_feedback"))
    try:
        message_payload: dict[str, object] = {}
        scope = submission.metadata.get("reply_feedback_scope")
        if scope is not None:
            target = await resolve_feedback_target(
                chat_store, user_id=submission.user_id, session_id=submission.session_id,
                persona_id=active_persona_id, message_id=submission.reply_to_message_id,
            )
            if target is None or scope not in REPLY_FEEDBACK_SCOPES:
                return MessageDispatchOutcome(
                    success=False, user_id=submission.user_id, session_id=submission.session_id,
                    turn_id=submission.turn_id, error_code="REPLY_FEEDBACK_UNAVAILABLE",
                    error_message=t("chat.dispatch.errors.reply_feedback_unavailable"),
                )
            submission.metadata.update(
                feedback_target_message_id=target.message_id,
                feedback_target_turn_id=target.turn_id,
            )
            message_payload.update({key: submission.metadata[key] for key in REPLY_FEEDBACK_FIELDS})
        if recall_feedback is not None:
            message_payload["recall_feedback"] = recall_feedback.to_dict()
        if submission.interaction_kind is not None:
            message_payload["interaction_kind"] = submission.interaction_kind
            message_payload[FIRST_CONTEXT_METADATA_KEY] = dict(
                submission.metadata[FIRST_CONTEXT_METADATA_KEY]
            )
        reasoning_preference = str(
            submission.metadata.get("reasoning_preference") or ""
        ).strip().lower()
        if reasoning_preference in _REASONING_PREFERENCES:
            message_payload["reasoning_preference"] = reasoning_preference
        if submission.metadata.get("fixed_reasoning") is not None:
            fixed = FixedReasoning.model_validate(submission.metadata["fixed_reasoning"])
            message_payload["reasoning_effort"] = fixed.effort.value
        runtime_envelope = _build_runtime_envelope(submission)
        result = await chat_store.create_user_turn_once(
            session_id=submission.session_id,
            user_id=submission.user_id,
            turn_id=submission.turn_id,
            message_text=submission.message,
            attachment_payloads=submission.attachments,
            message_payload=message_payload or None,
            created_at_ms=created_at_ms,
            reply_to_message_id=submission.reply_to_message_id,
            persona_id=active_persona_id,
            runtime_envelope=runtime_envelope.model_dump(mode="json"),
            request_fingerprint=submission.request_fingerprint,
        )
        return _accepted_turn(
            result, user_id=submission.user_id, session_id=submission.session_id, turn_id=submission.turn_id,
            source=submission.source, runtime_namespace=submission.runtime_namespace,
        )
    except ChatTurnConflictError:
        return _turn_conflict_outcome(
            user_id=submission.user_id, session_id=submission.session_id, turn_id=submission.turn_id,
        )
    except Exception:
        return _persistence_failed(
            user_id=submission.user_id, session_id=submission.session_id, turn_id=submission.turn_id,
        )


def _persistence_failed(*, user_id: str, session_id: str, turn_id: str) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False, user_id=user_id, session_id=session_id, turn_id=turn_id,
        error_code=CHAT_STORE_PERSIST_FAILED,
        error_message=t("chat.dispatch.errors.persist_failed", fallback="Chat turn persistence failed"),
    )


def _turn_conflict_outcome(
    *,
    user_id: str,
    session_id: str,
    turn_id: str,
) -> MessageDispatchOutcome:
    return MessageDispatchOutcome(
        success=False,
        user_id=user_id,
        session_id=session_id,
        turn_id=turn_id,
        error_code=CHAT_TURN_CONFLICT,
        error_message=t(
            "chat.dispatch.errors.turn_conflict",
            fallback=(
                "This send identifier was already used for different content. "
                "Send it again as a new message."
            ),
        ),
    )


def _build_runtime_envelope(submission: _UserMessageSubmission) -> UserTurnRuntimeEnvelope:
    return UserTurnRuntimeEnvelope(
        source=submission.source, user_id=submission.user_id, session_id=submission.session_id,
        turn_id=submission.turn_id, message=submission.message, attachments=submission.attachments,
        reply_to_message_id=submission.reply_to_message_id, workspace_path=submission.workspace_path,
        interaction_kind=submission.interaction_kind, metadata=submission.metadata,
        runtime_namespace=submission.runtime_namespace, client_environment=submission.client_environment,
    )


def _build_request_fingerprint(runtime_envelope: dict[str, object]) -> str:
    request_identity = dict(runtime_envelope)
    raw_metadata = request_identity.get("metadata")
    metadata = dict(raw_metadata) if isinstance(raw_metadata, dict) else {}
    request_identity["metadata"] = {key: value for key, value in metadata.items() if not key.startswith("l2_batch_")}
    canonical = json.dumps(
        request_identity,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _resolve_active_persona_id() -> str | None:
    try:
        from ..personality.persona_repository import PersonaRepository
        from ..utils.runtime import get_runtime_paths

        repo = PersonaRepository(str(get_runtime_paths().persona_registry_db_path))
        await repo.init()
        active_id = await repo.get_active_id()
    except Exception:
        return None
    return str(active_id or "").strip() or None
