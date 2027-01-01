from __future__ import annotations

import pytest

from magi.chat.projector import ChatProjector
from magi.events.domain_payloads import AssistantResponseProduced, UserMessageReceived
from magi.events.events import Event, EventTypes


class _FakeEventBus:
    def __init__(self) -> None:
        self.events: list[Event] = []

    async def publish(self, event: Event) -> None:
        self.events.append(event)


@pytest.mark.asyncio
async def test_chat_projector_publishes_canonical_user_and_assistant_events() -> None:
    bus = _FakeEventBus()
    projector = ChatProjector(event_bus=bus)

    await projector.project_user_message(
        standalone_text=False,
        message_id="msg-user-1",
        user_id="u1",
        session_id="s1",
        turn_id="turn-1",
        content="hello",
        created_at_ms=1000,
        interaction_kind="recall_feedback",
    )
    await projector.project_assistant_message(
        message_id="msg-assistant-1",
        user_id="u1",
        session_id="s1",
        turn_id="turn-1",
        content="world",
        created_at_ms=1200,
    )

    assert [event.type for event in bus.events] == [
        EventTypes.USER_MESSAGE_RECEIVED,
        EventTypes.ASSISTANT_RESPONSE_PRODUCED,
    ]

    user_event = bus.events[0]
    assistant_event = bus.events[1]

    assert isinstance(user_event.data, UserMessageReceived)
    assert isinstance(assistant_event.data, AssistantResponseProduced)

    assert user_event.data.content == "hello"
    assert user_event.data.interaction_kind == "recall_feedback"
    assert assistant_event.data.content == "world"

    assert user_event.data.context.session_id == "s1"
    assert user_event.data.context.turn_id == "turn-1"
    assert user_event.data.context.user_id == "u1"
    assert user_event.data.context.task_id is None

    assert user_event.data.message_id == "msg-user-1"
    assert assistant_event.data.message_id == "msg-assistant-1"
    assert user_event.data.metadata == {}

    assert user_event.timestamp == 1.0
    assert assistant_event.timestamp == 1.2
    assert user_event.correlation_id == "turn-1"
    assert user_event.source == "chat"
    assert assistant_event.source == "chat"


@pytest.mark.asyncio
async def test_chat_projector_skips_empty_content() -> None:
    bus = _FakeEventBus()
    projector = ChatProjector(event_bus=bus)

    await projector.project_user_message(
        standalone_text=True,
        message_id="msg-empty",
        user_id="u1",
        session_id="s1",
        turn_id="turn-1",
        content="   ",
        created_at_ms=1000,
    )
    await projector.project_assistant_message(
        message_id="msg-empty-2",
        user_id="u1",
        session_id="s1",
        turn_id="turn-1",
        content="",
        created_at_ms=1000,
    )

    assert bus.events == []


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["user", "assistant"])
async def test_chat_projection_preserves_committed_time_against_metadata_override(role):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from magi.memory.event_translation import translate

    bus = SimpleNamespace(publish=AsyncMock(return_value=True))
    projector = ChatProjector(event_bus=bus)
    project = projector.project_user_message if role == "user" else projector.project_assistant_message
    await project(
        message_id="committed-message", user_id="user", session_id="session", turn_id="turn",
        content="Saved prose", created_at_ms=1234000,
        **({"standalone_text": True, "metadata": {"created_at": 9999999999, "timestamp": 9999999999}} if role == "user" else {}),
    )
    event = bus.publish.await_args.args[0]
    event.metadata.update(user_id="other", session_id="other", source_item_id="other", content="forged")
    memory_event = translate(event)
    assert memory_event.source_item_id == memory_event.idempotency_key == "committed-message"
    assert memory_event.author_type == role
    assert (memory_event.user_id, memory_event.session_id, memory_event.content) == ("user", "session", "Saved prose")
    assert event.timestamp == 1234.0
    assert memory_event.timestamp == 1234.0
    assert memory_event.created_at == 1234.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "standalone", "interaction_kind"),
    [
        ("Do you remember me?", True, None),
        ("记住我不吃香菜", False, None),
        ("记住我不吃香菜", True, "recall_feedback"),
    ],
)
async def test_only_plain_remember_commands_own_the_explicit_marker(text, standalone, interaction_kind):
    bus = _FakeEventBus()
    await ChatProjector(event_bus=bus).project_user_message(
        message_id="user-message", session_id="session", turn_id="turn", user_id="user",
        content=text, created_at_ms=1000, standalone_text=standalone, interaction_kind=interaction_kind,
        metadata={"explicit_memory": True},
    )
    assert bus.events[0].data.remember_route is None


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["忘记我的停车位", "记住这件事", "Remember this."])
async def test_memory_controls_project_as_interactions_without_factual_authority(content):
    from magi.memory.evidence.classifier import classify_event_evidence
    from magi.memory.event_translation import translate

    bus = _FakeEventBus()
    await ChatProjector(event_bus=bus).project_user_message(
        standalone_text=True,
        message_id="user-message", session_id="session", turn_id="turn", user_id="user",
        content=content, created_at_ms=1000,
    )
    event = translate(bus.events[0])
    assert event.cognition_eligible is False
    assert classify_event_evidence(event).evidence_class == "user_request"


@pytest.mark.asyncio
async def test_committed_user_message_owns_identity_content_and_author():
    from magi.memory.event_translation import translate

    bus = _FakeEventBus()
    await ChatProjector(event_bus=bus).project_user_message(
        standalone_text=True,
        user_id="user", session_id="session", turn_id="turn", message_id="message",
        content="Committed row", created_at_ms=1234000,
        metadata={
            "user_id": "other", "session_id": "other", "turn_id": "other", "task_id": "other",
            "author_type": "assistant", "content": "substituted", "content_type": "runtime_derivation",
            "source_item_id": "other", "idempotency_key": "other", "interaction_kind": "recall_feedback",
        },
    )
    row = translate(bus.events[0])
    assert row is not None
    assert (row.session_id, row.turn_id, row.user_id, row.task_id) == ("session", "turn", "user", None)
    assert row.source_item_id == row.idempotency_key == "message"
    assert (row.author_type, row.content_type, row.content) == ("user", "text", "Committed row")
    assert row.cognition_eligible and row.metadata_json == {"standalone_owner_turn": True}
