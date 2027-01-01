"""Projection of committed chat content into canonical domain events on the bus."""

from __future__ import annotations

from .first_context_projection import extract_chat_projection_metadata
from .memory_commands import remember_route
from ..events.domain_payloads import (
    AssistantResponseProduced,
    TaskContext,
    UserMessageReceived,
)
from ..events.explicit_memory import (
    CLARIFY_MEMORY_INTERACTION_KIND,
    FORGET_MEMORY_INTERACTION_KIND,
    explicit_forget_topic,
)
from ..events.events import (
    Event,
    EventLevel,
    EventTypes,
    REQUIRE_SUBSCRIBER_DELIVERY_METADATA_KEY,
)


CHAT_MEMORY_SOURCE = "chat"


class ChatProjector:
    """Project committed chat rows with their original acceptance time on the bus."""

    def __init__(self, *, event_bus) -> None:
        self._event_bus = event_bus

    async def project_user_message(
        self,
        *,
        message_id: str,
        user_id: str,
        session_id: str,
        turn_id: str,
        content: str,
        created_at_ms: int,
        interaction_kind: str | None = None,
        standalone_text: bool,
        metadata: dict[str, object] | None = None,
    ) -> bool:
        normalized_content = str(content or "").strip()
        if not normalized_content:
            return True
        event_metadata = extract_chat_projection_metadata(metadata or {})
        if "reply_feedback_scope" in event_metadata:
            standalone_text = False
        command = remember_route(normalized_content) if standalone_text and not interaction_kind else None
        if command == "clarify":
            interaction_kind = CLARIFY_MEMORY_INTERACTION_KIND
        elif standalone_text and not interaction_kind and explicit_forget_topic(normalized_content) is not None:
            interaction_kind = FORGET_MEMORY_INTERACTION_KIND
        payload = UserMessageReceived(
            message_id=message_id,
            standalone_owner_turn=standalone_text and not interaction_kind,
            remember_route=command,
            content=normalized_content,
            context=TaskContext(
                session_id=session_id,
                turn_id=turn_id,
                task_id=None,
                user_id=user_id,
            ),
            interaction_kind=str(interaction_kind or "").strip() or None,
            metadata=event_metadata,
        )
        published = await self._event_bus.publish(
            Event(
                type=EventTypes.USER_MESSAGE_RECEIVED,
                data=payload,
                source=CHAT_MEMORY_SOURCE,
                level=EventLevel.INFO,
                timestamp=float(created_at_ms) / 1000.0,
                correlation_id=turn_id,
            )
        )
        if published is False:
            raise RuntimeError("Chat user-message projection was not delivered")
        return True

    async def project_assistant_message(
        self,
        *,
        message_id: str,
        user_id: str,
        session_id: str,
        turn_id: str,
        content: str,
        created_at_ms: int,
    ) -> bool:
        normalized_content = str(content or "").strip()
        if not normalized_content:
            return True
        payload = AssistantResponseProduced(
            message_id=message_id, content=normalized_content,
            context=TaskContext(session_id=session_id, turn_id=turn_id, task_id=None, user_id=user_id),
        )
        published = await self._event_bus.publish(
            Event(
                type=EventTypes.ASSISTANT_RESPONSE_PRODUCED,
                data=payload,
                source=CHAT_MEMORY_SOURCE,
                level=EventLevel.INFO,
                timestamp=float(created_at_ms) / 1000.0,
                correlation_id=turn_id,
                metadata={REQUIRE_SUBSCRIBER_DELIVERY_METADATA_KEY: True},
            )
        )
        if published is False:
            raise RuntimeError("Chat assistant-message projection was not delivered")
        return True
