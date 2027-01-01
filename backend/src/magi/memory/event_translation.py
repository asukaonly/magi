"""Project admitted domain events without fabricating an intermediate event."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from magi.events.domain_payloads import AssistantResponseProduced, SpanCompleted, TaskContext, UserMessageReceived
from magi.events.events import Event, EventLevel, EventTypes
from magi.events.payload_helpers import expect_payload

from .event_contracts import AuthorType, ContentType, MemoryEvent, project_memory_event
from .chat_learning import chat_learning_metadata


def _from_user_message(event: Event) -> MemoryEvent:
    message = expect_payload(event, UserMessageReceived)
    metadata: dict[str, Any] = {}
    if (first_context := message.metadata.get("first_context")) is not None:
        metadata["first_context"] = first_context
    if event.source == "chat":
        restriction = chat_learning_metadata({
            **message.metadata,
            "content": message.content,
            "interaction_kind": message.interaction_kind,
            "explicit_memory": message.standalone_owner_turn and message.remember_route == "note",
        })
        if restriction:
            metadata.update(restriction)
        elif message.standalone_owner_turn and not message.interaction_kind:
            metadata["standalone_owner_turn"] = True
            if message.remember_route == "note":
                metadata["explicit_memory"] = True
            if message.remember_route in {"note", "conversation"}:
                metadata["projection"] = {"retrieval_terms": ["记忆请求", "memory request"]}
    if message.interaction_kind:
        metadata["interaction_kind"] = message.interaction_kind
    return project_memory_event(
        event, message.context,
        event_type=EventTypes.USER_MESSAGE, content=message.content,
        author_type=AuthorType.USER.label, content_type=ContentType.TEXT.label,
        source_item_id=message.message_id, idempotency_key=message.message_id,
        interaction_kind=message.interaction_kind, metadata_json=metadata or None,
        created_at=float(event.timestamp),
    )


def _from_assistant_response(event: Event) -> MemoryEvent:
    message = expect_payload(event, AssistantResponseProduced)
    return project_memory_event(
        event, message.context,
        event_type=EventTypes.AI_RESPONSE, content=message.content,
        author_type=AuthorType.ASSISTANT.label, content_type=ContentType.TEXT.label,
        source_item_id=message.message_id, idempotency_key=message.message_id,
        created_at=float(event.timestamp),
    )


def _from_span_completed(event: Event) -> MemoryEvent | None:
    span = expect_payload(event, SpanCompleted)
    if span.node_type not in {"skill_call", "tool_invocation"} or not span.name:
        return None
    attributes = span.attributes
    context = TaskContext(
        session_id=attributes.get("session_id"),
        turn_id=span.turn_id,
        task_id=attributes.get("task_id"),
        user_id=attributes.get("user_id"),
    )
    is_skill = span.node_type == "skill_call"
    action = f"skill:{span.name}" if is_skill else span.name
    success = span.status == "ok" and span.error is None and attributes.get("success") is True
    metadata = {
        "tool_category": "skill" if is_skill else attributes.get("tool_category"),
        "duration_ms": attributes.get("execution_time_ms", span.duration_ms),
        "started_at": attributes.get("started_at", span.started_at_ms / 1000),
        "finished_at": attributes.get("finished_at", span.ended_at_ms / 1000),
        "input": attributes.get("args_summary"),
        "output": attributes.get("result_summary"),
        "error": span.error.message if span.error else None,
    }
    if is_skill:
        metadata.update(
            skill_name=span.name,
            fork_mode=attributes.get("fork_mode"),
            allowed_tools=attributes.get("allowed_tools"),
        )
    return project_memory_event(
        event, context, event_type=EventTypes.ACTION_EXECUTED,
        content=action, source_item_id=action, metadata_json=metadata,
        author_type=AuthorType.TOOL.label, content_type=ContentType.TOOL_RESULT.label,
        level=event.level if success else max(event.level, EventLevel.ERROR),
    )


_TRANSLATORS: dict[str, Callable[[Event], MemoryEvent | None]] = {
    EventTypes.SPAN_COMPLETED: _from_span_completed,
    EventTypes.USER_MESSAGE_RECEIVED: _from_user_message,
    EventTypes.ASSISTANT_RESPONSE_PRODUCED: _from_assistant_response,
}
MEMORY_DOMAIN_EVENTS = tuple(_TRANSLATORS)


def translate(event: Event) -> MemoryEvent | None:
    """Ignore events owned by another ingestion path."""
    handler = _TRANSLATORS.get(event.type)
    return handler(event) if handler is not None else None
