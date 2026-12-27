"""Coordinate a user message through validation, acceptance and delivery."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, AsyncIterator

from magi.core.chat_assets.paths import normalize_chat_asset_component
from magi.core.runtime_bindings import require_runtime_command_queue
from magi.delivery.routing import DeliveryTargetValidator
from magi_plugin_sdk.endpoints import EndpointRef, IngressContext

from ..core.client_environment import ClientEnvironment
from ..core.logger import get_logger
from ..core.runtime_namespace import DEFAULT_RUNTIME_NAMESPACE
from ..events.first_context import (
    FIRST_CONTEXT_METADATA_KEY,
    FIRST_CONTEXT_STORY_INTERACTION_KIND,
    controlled_first_context_metadata,
)
from ..events.user_message_dispatch import (
    ASK_RESPONSE_ATTACHMENTS_UNSUPPORTED,
    ASK_RESPONSE_OPTION_REQUIRED,
    ASK_RESPONSE_RESOLVE_FAILED,
    CHAT_SCOPE_DELETED,
    CHAT_STORE_NOT_INITIALIZED,
    CHAT_STORE_PERSIST_FAILED,
    EMPTY_TURN,
    INVALID_CLIENT_TURN_ID,
    MALFORMED_ATTACHMENTS,
    RECALL_FEEDBACK_PENDING_ASK,
    RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED,
    RUNTIME_COMMAND_QUEUE_NOT_INITIALIZED,
    SESSION_ID_REQUIRED,
    MessageDispatchOutcome,
    NewTurnValidator,
)
from ..i18n import t
from ..llm import LLMScenario
from ..llm.foreground import reserve_foreground
from . import ingress_receipts
from .contracts import (
    CHAT_DELIVERY_STATE_ADMITTED,
    CHAT_DELIVERY_STATE_QUEUED,
    CHAT_DELIVERY_STATE_READY,
    CHAT_DELIVERY_STATE_TERMINAL,
)
from .first_context_projection import GUIDED_PROJECTION_TIMEOUT_SECONDS
from .ingress_delivery import (
    _build_successful_dispatch_outcome,
    _delivery_state_failed_outcome,
    _enqueue_runtime_user_message,
    _mark_delivery_stage,
    _mark_first_context_bootstrap_started,
    _mark_runtime_delivery_queued,
    _project_user_message,
)
from .ingress_interactions import (
    _resolve_new_turn_pending_interaction,
    resolve_control_interaction_broker,
    resolve_control_session_store,
)
from .ingress_models import (
    _IngressDependencies,
    _PersistedUserTurn,
    _UserMessageSubmission,
    _ValidatedUserMessage,
)
from .ingress_receipts import (
    _build_incoming_request_fingerprint,
    _load_existing_user_turn,
    _persist_user_message_turn,
)
from .ingress_submission import (
    _apply_user_prompt_submit_hook,
    _prepare_runtime_attachments,
    _validate_user_message_input,
)
from .provider import get_chat_projector, get_chat_store
from .session_mutations import chat_session_mutation

logger = get_logger(__name__)


@dataclass(slots=True)
class _TurnIngressLockState:
    lock: asyncio.Lock
    users: int = 0


_TURN_INGRESS_LOCKS: dict[str, _TurnIngressLockState] = {}


def get_chat_read_service():
    """Resolve the chat read service lazily to avoid startup cycles."""

    from .provider import get_chat_read_service as _get_chat_read_service

    return _get_chat_read_service()


@asynccontextmanager
async def _user_turn_ingress_lock(turn_id: str) -> AsyncIterator[None]:
    """Serialize first persistence for one client turn within the desktop runtime."""
    state = _TURN_INGRESS_LOCKS.get(turn_id)
    if state is None:
        state = _TurnIngressLockState(lock=asyncio.Lock())
        _TURN_INGRESS_LOCKS[turn_id] = state
    state.users += 1
    await state.lock.acquire()
    try:
        yield
    finally:
        state.lock.release()
        state.users -= 1
        if state.users == 0 and _TURN_INGRESS_LOCKS.get(turn_id) is state:
            _TURN_INGRESS_LOCKS.pop(turn_id, None)


async def dispatch_user_message(
    *,
    source: str,
    ingress_origin: EndpointRef | None = None,
    delivery_targets: tuple[EndpointRef, ...] | None = None,
    validate_delivery_targets: DeliveryTargetValidator | None = None,
    validate_new_turn: NewTurnValidator | None = None,
    user_id: str,
    message: str,
    session_id: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
    reply_to_message_id: str | None = None,
    workspace_path: str | None = None,
    client_turn_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    runtime_namespace: str | None = None,
    interaction_kind: str | None = None,
    first_context: dict[str, Any] | None = None,
    client_environment: ClientEnvironment | None = None,
) -> MessageDispatchOutcome:
    """Resolve chat-owned metadata and enqueue a user-message runtime command."""

    user_id, dependencies, validated, early_outcome = await _prepare_ingress_start(
        user_id=user_id,
        session_id=session_id,
        message=message,
        attachments=attachments,
    )
    if early_outcome is not None:
        return early_outcome
    assert dependencies is not None and validated is not None
    try:
        turn_id = (
            normalize_chat_asset_component(
                client_turn_id,
                label="client_turn_id",
            )
            if client_turn_id is not None
            else f"turn_{uuid.uuid4().hex[:12]}"
        )
    except ValueError:
        return MessageDispatchOutcome(
            success=False,
            user_id=user_id,
            session_id=validated.session_id,
            error_code=INVALID_CLIENT_TURN_ID,
            error_message=t(
                "chat.dispatch.errors.client_turn_id_invalid",
                fallback="The send identifier is invalid. Send the message again.",
            ),
        )
    # Only the trusted ingress adapter can supply an origin; metadata cannot.
    metadata = dict(metadata or {})
    metadata.pop("ingress", None)
    if source != "api":
        metadata.pop("record_selection", None)
    metadata.pop("delivery_targets", None)
    if delivery_targets is not None:
        if len(delivery_targets) > 32 or len(set(delivery_targets)) != len(delivery_targets):
            raise ValueError("Delivery destinations must be unique and limited to 32")
        metadata["delivery_targets"] = [target.to_dict() for target in delivery_targets]
    if ingress_origin is None:
        if source not in {"api", "magi-chat", "chat_sse"}:
            raise ValueError("External chat input requires a host-resolved origin")
        ingress_origin = EndpointRef(None, "chat_sse", validated.session_id)
    ingress = IngressContext(
        kind="message", event_id=turn_id, origin=ingress_origin, reply_to=ingress_origin,
        channel_clear_generation=metadata.get("channel_clear_generation"),
    )
    metadata["ingress"] = ingress.to_dict()
    request_fingerprint = _build_incoming_request_fingerprint(
        source=source,
        user_id=user_id,
        validated=validated,
        turn_id=turn_id,
        reply_to_message_id=reply_to_message_id,
        workspace_path=workspace_path,
        metadata=metadata,
        runtime_namespace=runtime_namespace,
        interaction_kind=interaction_kind,
        first_context=first_context,
    )

    # This shared boundary makes attachment preparation, chat persistence, L1
    # projection, and runtime enqueue one indivisible operation relative to a
    # destructive memory clear. The clear path acquires the matching exclusive
    # boundary before it enters the memory barrier, preserving lock order.
    async with chat_session_mutation(validated.session_id), dependencies.runtime_command_queue.user_message_operation():
        if await dependencies.runtime_command_queue.is_user_message_scope_blocked(
            user_id=user_id,
            session_id=validated.session_id,
            turn_id=turn_id,
        ):
            return MessageDispatchOutcome(
                success=False,
                user_id=user_id,
                session_id=validated.session_id,
                turn_id=turn_id,
                error_code=CHAT_SCOPE_DELETED,
                error_message=t(
                    "chat.dispatch.errors.scope_deleted",
                    fallback="This conversation or message was deleted. Start a new conversation.",
                ),
            )
        async with _user_turn_ingress_lock(turn_id):
            submission, persisted, retry_error = await _load_existing_user_turn(
                dependencies.chat_store,
                source=source,
                user_id=user_id,
                validated=validated,
                turn_id=turn_id,
                reply_to_message_id=reply_to_message_id,
                workspace_path=workspace_path,
                metadata=metadata,
                runtime_namespace=runtime_namespace,
                interaction_kind=interaction_kind,
                request_fingerprint=request_fingerprint,
            )
            if retry_error is not None:
                return retry_error

            if persisted is None:
                # Reject stale submissions before pending interactions or plugin hooks
                # see the text. Revalidate after those awaits at the persistence boundary.
                if validate_new_turn is not None:
                    validate_new_turn(await ingress_receipts._resolve_active_persona_id())
                pending_outcome = await _resolve_new_turn_pending_interaction(
                    user_id=user_id,
                    validated=validated,
                    metadata=metadata,
                )
                if pending_outcome is not None:
                    return pending_outcome
                if delivery_targets:
                    if validate_delivery_targets is None:
                        raise RuntimeError("Delivery target validation is not configured")
                    await validate_delivery_targets(delivery_targets)
                submission = await _prepare_user_message_submission(
                    source=source,
                    user_id=user_id,
                    validated=validated,
                    reply_to_message_id=reply_to_message_id,
                    workspace_path=workspace_path,
                    turn_id=turn_id,
                    metadata=metadata,
                    runtime_namespace=runtime_namespace,
                    interaction_kind=interaction_kind,
                    first_context=first_context,
                    request_fingerprint=request_fingerprint,
                )
                # Advisory transport facts are excluded from message identity. A
                # retry keeps the first accepted snapshot even if the device moved.
                submission.client_environment = client_environment
                hook_error = await _apply_user_prompt_submit_hook(submission)
                if hook_error is not None:
                    return hook_error

                persisted, persist_error = await _persist_user_message_turn(
                    dependencies.chat_store,
                    submission,
                    validate_new_turn=validate_new_turn,
                )
                if persist_error is not None:
                    return persist_error
            assert submission is not None and persisted is not None

            return await _deliver_accepted_turn(dependencies, submission, persisted)


async def _deliver_accepted_turn(
    dependencies: _IngressDependencies,
    submission: _UserMessageSubmission,
    persisted: _PersistedUserTurn,
) -> MessageDispatchOutcome:
    # Projection may wake a worker before the chat command is even visible.
    # Never block admission, or prolong the window on an already queued retry.
    with ExitStack() as rollback:
        if persisted.delivery_state == CHAT_DELIVERY_STATE_READY:
            guided = submission.interaction_kind == FIRST_CONTEXT_STORY_INTERACTION_KIND
            reservation = reserve_foreground(
                LLMScenario.CORE, ttl_seconds=GUIDED_PROJECTION_TIMEOUT_SECONDS + 1.0 if guided else 2.0,
            )
            rollback.callback(reservation.release)
        if not persisted.projection_completed:
            projection_confirmed, projection_error = await _project_user_message(submission, persisted)
            if projection_error is not None:
                return projection_error
            if projection_confirmed:
                stage_error = await _mark_delivery_stage(
                    dependencies.chat_store,
                    submission,
                    persisted,
                    stage="projection",
                )
                if stage_error is not None:
                    return stage_error
                persisted.projection_completed = True

        if persisted.delivery_state == CHAT_DELIVERY_STATE_READY:
            command_id, enqueue_error = await _enqueue_runtime_user_message(
                dependencies.runtime_command_queue,
                submission,
                persisted,
            )
            if enqueue_error is not None:
                return enqueue_error
            assert command_id is not None
            # The command now owns the opportunity, even if its receipt needs recovery.
            rollback.pop_all()
            stage_error = await _mark_runtime_delivery_queued(
                dependencies.chat_store,
                submission,
                persisted,
                command_id=command_id,
            )
            if stage_error is not None:
                return stage_error
        elif persisted.delivery_state not in {
            CHAT_DELIVERY_STATE_QUEUED,
            CHAT_DELIVERY_STATE_ADMITTED,
            CHAT_DELIVERY_STATE_TERMINAL,
        }:
            return _delivery_state_failed_outcome(submission, persisted)

    bootstrap_error = await _mark_first_context_bootstrap_started(
        submission,
        persisted,
    )
    if bootstrap_error is not None:
        return bootstrap_error

    return await _build_successful_dispatch_outcome(
        dependencies.runtime_command_queue,
        submission,
        persisted,
    )


async def _prepare_ingress_start(
    *,
    user_id: str,
    session_id: str | None,
    message: str,
    attachments: list[dict[str, Any]] | None,
) -> tuple[
    str,
    _IngressDependencies | None,
    _ValidatedUserMessage | None,
    MessageDispatchOutcome | None,
]:
    from ..identity import canonicalize_user_id

    user_id = str(canonicalize_user_id(user_id))
    dependencies, dependency_error = _resolve_ingress_dependencies(user_id)
    if dependency_error is not None:
        return user_id, None, None, dependency_error
    validated, validation_error = _validate_user_message_input(
        user_id=user_id,
        session_id=session_id,
        message=message,
        attachments=attachments,
    )
    if validation_error is not None:
        return user_id, dependencies, None, validation_error
    assert validated is not None
    return user_id, dependencies, validated, None


def _resolve_ingress_dependencies(
    user_id: str,
) -> tuple[_IngressDependencies | None, MessageDispatchOutcome | None]:
    try:
        runtime_command_queue = require_runtime_command_queue()
    except RuntimeError:
        return None, MessageDispatchOutcome(
            success=False,
            user_id=user_id,
            error_code=RUNTIME_COMMAND_QUEUE_NOT_INITIALIZED,
            error_message=t(
                "chat.dispatch.errors.runtime_command_queue_not_initialized",
                fallback="Runtime command queue is not initialized. Please complete onboarding or check the saved configuration.",
            ),
        )
    try:
        chat_store = get_chat_store()
    except RuntimeError:
        return None, MessageDispatchOutcome(
            success=False,
            user_id=user_id,
            error_code=CHAT_STORE_NOT_INITIALIZED,
            error_message=t(
                "chat.dispatch.errors.chat_store_not_initialized",
                fallback="Chat store is not initialized.",
            ),
        )
    return _IngressDependencies(runtime_command_queue, chat_store), None


async def _prepare_user_message_submission(
    *,
    source: str,
    user_id: str,
    validated: _ValidatedUserMessage,
    reply_to_message_id: str | None,
    workspace_path: str | None,
    turn_id: str,
    metadata: dict[str, Any] | None,
    runtime_namespace: str | None,
    interaction_kind: str | None,
    first_context: dict[str, Any] | None,
    request_fingerprint: str,
) -> _UserMessageSubmission:
    prepared_attachments = await _prepare_runtime_attachments(
        session_id=validated.session_id,
        turn_id=turn_id,
        attachments=validated.attachments,
    )
    normalized_workspace_path = await _resolve_workspace_path(
        user_id=user_id,
        session_id=validated.session_id,
        workspace_path=workspace_path,
    )
    normalized_reply_to_message_id = str(reply_to_message_id or "").strip() or None
    normalized_metadata = dict(metadata or {})
    normalized_metadata.pop("interaction_kind", None)
    normalized_metadata.pop(FIRST_CONTEXT_METADATA_KEY, None)
    controlled_metadata = controlled_first_context_metadata(
        interaction_kind=interaction_kind,
        first_context=first_context,
    )
    normalized_metadata.update(controlled_metadata)
    if normalized_reply_to_message_id is not None:
        normalized_metadata["reply_to_message_id"] = normalized_reply_to_message_id
    return _UserMessageSubmission(
        source=str(source or "").strip() or "api",
        user_id=user_id,
        session_id=validated.session_id,
        turn_id=turn_id,
        message=validated.message,
        attachments=prepared_attachments,
        reply_to_message_id=normalized_reply_to_message_id,
        workspace_path=normalized_workspace_path,
        interaction_kind=(FIRST_CONTEXT_STORY_INTERACTION_KIND if controlled_metadata else None),
        metadata=normalized_metadata,
        runtime_namespace=str(runtime_namespace or "").strip() or DEFAULT_RUNTIME_NAMESPACE,
        request_fingerprint=request_fingerprint,
    )


async def _resolve_workspace_path(
    *,
    user_id: str,
    session_id: str,
    workspace_path: str | None,
) -> str | None:
    normalized_workspace_path = str(workspace_path or "").strip() or None
    if normalized_workspace_path is not None:
        return normalized_workspace_path
    try:
        read_service = get_chat_read_service()
        session_summary = await read_service.aget_session_summary(user_id, session_id)
    except Exception:
        return None
    if session_summary is None:
        return None
    return str(session_summary.workspace_path or "").strip() or None


__all__ = [
    "ASK_RESPONSE_ATTACHMENTS_UNSUPPORTED",
    "ASK_RESPONSE_OPTION_REQUIRED",
    "ASK_RESPONSE_RESOLVE_FAILED",
    "CHAT_STORE_NOT_INITIALIZED",
    "CHAT_STORE_PERSIST_FAILED",
    "EMPTY_TURN",
    "INVALID_CLIENT_TURN_ID",
    "MALFORMED_ATTACHMENTS",
    "MessageDispatchOutcome",
    "RUNTIME_COMMAND_QUEUE_ENQUEUE_FAILED",
    "RUNTIME_COMMAND_QUEUE_NOT_INITIALIZED",
    "RECALL_FEEDBACK_PENDING_ASK",
    "SESSION_ID_REQUIRED",
    "dispatch_user_message",
    "get_chat_read_service",
    "get_chat_projector",
    "get_chat_store",
    "require_runtime_command_queue",
    "resolve_control_interaction_broker",
    "resolve_control_session_store",
]
