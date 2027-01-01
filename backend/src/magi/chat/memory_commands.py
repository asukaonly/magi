"""Resolve standalone owner commands against their one visible transcript row."""

from __future__ import annotations

from magi.agent.run_triggers import MAGI_NATIVE_SOURCES
from magi.agent.task_agents.common import ExecutionRequest, IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.events.explicit_memory import RememberRoute, remember_input
from magi.memory.privacy_filter import should_exclude_event_from_llm
from magi.memory.use_context import current_use

from .contracts import ChatMessageRecord
from .ports import ChatRepository


def remember_route(text: str) -> RememberRoute | None:
    """Reserve local handling for literal notes, unresolved pointers and protected content."""
    note = remember_input(text)
    if note is None:
        return None
    if not note.statement:
        return "clarify"
    if note.verbatim or should_exclude_event_from_llm({"source": "chat", "content": text}, is_local_provider=False):
        return "note"
    return "conversation"


def standalone_owner_message(payload: UserMessagePayload) -> bool:
    """A reply, scoped read or external delivery is not a global memory command."""
    ingress = payload.ingress
    if ingress is not None and (
        ingress.origin.registry_key != "chat_sse" or ingress.origin.target_id != payload.session_id
        or ingress.reply_to != ingress.origin
    ):
        return False
    return (
        payload.source in MAGI_NATIVE_SOURCES and payload.run_disposition == "message"
        and not any((
            payload.personal_task_id, payload.first_context, payload.reply_to_message_id,
            payload.delivery_targets, payload.reply_feedback_scope, payload.recall_feedback,
            payload.attachments, payload.skill_invocation, payload.interaction_kind,
        ))
    )


def memory_command_turn(context: ChatRuntimeContext) -> UserMessagePayload | None:
    """Bind a command to the current unscoped chat turn before admission and execution."""
    payload = context.user_payload
    if (
        context.incoming_fact_kind is not IncomingFactKind.USER_MESSAGE or context.recall_feedback
        or not context.user_id or not context.session_id or payload is None or not payload.turn_id
        or payload.record_selection is not None or not standalone_owner_message(payload)
        or (payload.user_id, payload.session_id, payload.content)
        != (context.user_id, context.session_id, context.latest_user_message)
    ):
        return None
    return payload


async def committed_memory_command(
    chat: ChatRepository | None, request: ExecutionRequest,
) -> ChatMessageRecord | None:
    """Read back the exact user command. Reject changed, ambiguous or provisional input."""
    context = request.context
    if chat is None or not isinstance(context, ChatRuntimeContext):
        return None
    payload = memory_command_turn(context)
    if payload is None or not payload.turn_id:
        return None
    use = current_use()
    if use is not None:
        if use.audience != "local" or use.records is not None or not use.permits_private(payload.user_id):
            return None
    rows = await chat.list_messages_for_turn(turn_id=payload.turn_id)
    originals = [
        row for row in rows
        if row.role == "user" and row.user_id == payload.user_id and row.session_id == payload.session_id
        and row.turn_id == payload.turn_id and row.is_visible and not row.replaced_by_message_id
    ]
    if len(originals) != 1:
        return None
    message = originals[0]
    if not message.is_final or message.reply_to_message_id or (message.content_text or "").strip() != payload.content.strip():
        return None
    if use is not None:
        await use.recheck()
    return message
