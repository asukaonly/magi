from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from _shared.chat_inputs import accept_chat_input
from _shared.chat_stores import build_chat_reader
from magi.chat.session_mutations import chat_session_mutation
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.surface_writes import ChatSurfaceWriteService
from magi.chat import surface_writes as surface_writes_module


class _FakeChatStore:
    def __init__(self) -> None:
        self.messages: dict[str, object] = {}
        self.appended: list[object] = []
        self.bumped_sessions: list[str] = []

    async def append_message(self, record, **kwargs):  # type: ignore[no-untyped-def]
        self.messages[record.message_id] = record
        self.appended.append(record)

    async def next_sequence_no(self, *, session_id: str) -> int:
        return len(self.appended) + 1

    async def bump_history_version(self, session_id: str) -> None:
        self.bumped_sessions.append(session_id)

    async def get_message(self, message_id: str):
        return self.messages.get(message_id)


class _FakeNotifier:
    def __init__(self) -> None:
        self.upserts: list[tuple[str, str, str]] = []
        self.hidden: list[tuple[str, str, str]] = []

    async def broadcast_chat_message_upsert(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> None:
        self.upserts.append((user_id, session_id, message_id))

    async def broadcast_chat_message_hidden(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> None:
        self.hidden.append((user_id, session_id, message_id))


@pytest.fixture
def chat_surface(monkeypatch: pytest.MonkeyPatch):
    store = _FakeChatStore()
    notifier = _FakeNotifier()
    monkeypatch.setattr(surface_writes_module, "get_chat_store", lambda: store)
    monkeypatch.setattr(surface_writes_module, "get_chat_message_notifier", lambda: notifier)
    return ChatSurfaceWriteService(), store, notifier


@pytest.mark.asyncio
async def test_late_bootstrap_waits_for_ingress_and_leaves_the_user_turn_last(
    chat_surface, runtime_paths_with_schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, notifier = chat_surface
    reader = build_chat_reader(runtime_paths=runtime_paths_with_schema)
    store = SqliteChatRepository(db_path=str(runtime_paths_with_schema.chat_db_path))
    monkeypatch.setattr(surface_writes_module, "get_chat_store", lambda: store)
    emit = AsyncMock()
    monkeypatch.setattr(service, "_emit_bootstrap_notification", emit)
    session = await reader.acreate_new_session("user")
    async with chat_session_mutation(session):
        opening = asyncio.create_task(service.persist_bootstrap_assistant_message(
            session_id=session, user_id="user", turn_id="late", content="Late greeting",
        ))
        await asyncio.sleep(0)
        assert not opening.done()
        await accept_chat_input(store,
            session_id=session, user_id="user", turn_id="first", message_text="Call me Alex",
            created_at_ms=1_700_000_000_000,
        )
    assert await opening is None
    assert await store.get_turn("late") is None
    assert [row.turn_id for row in await store.list_messages(session_id=session)] == ["first"]
    assert not notifier.upserts
    emit.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_one_opening_can_commit_to_a_fresh_owned_session(
    chat_surface, runtime_paths_with_schema, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, _, notifier = chat_surface
    reader = build_chat_reader(runtime_paths=runtime_paths_with_schema)
    store = SqliteChatRepository(db_path=str(runtime_paths_with_schema.chat_db_path))
    monkeypatch.setattr(surface_writes_module, "get_chat_store", lambda: store)
    emit = AsyncMock()
    monkeypatch.setattr(service, "_emit_bootstrap_notification", emit)
    session = await reader.acreate_new_session("user")

    async def greet(turn_id: str, user_id: str = "user") -> str | None:
        return await service.persist_bootstrap_assistant_message(
            session_id=session, user_id=user_id, turn_id=turn_id, content="Hello",
        )

    assert await greet("foreign", "other") is None
    results = await asyncio.gather(greet("one"), greet("two"))
    assert results.count(None) == 1
    messages = await store.list_messages(session_id=session)
    assert len(messages) == 1 and messages[0].message_id in results
    assert notifier.upserts == [("user", session, messages[0].message_id)]
    emit.assert_awaited_once()


@pytest.mark.asyncio
async def test_command_failure_result_does_not_emit_missing_invocation_id(runtime_paths_with_schema) -> None:
    from _shared.command_chat import open_command_store
    from magi.chat.command_transcript import CommandSubmission, CommandTranscript
    from magi.core.command_models import CommandRunResult

    store = await open_command_store(runtime_paths_with_schema, user_id="u1", session_id="s1")
    notifier = _FakeNotifier()
    transcript = CommandTranscript(store, notifier.broadcast_chat_message_upsert)
    command = CommandSubmission(
        user_id="u1", session_id="s1", idempotency_key="cmd-1", tool_name="ghost",
        arguments={}, invocation_text="/ghost", agent_id="u1", workspace=None,
    )
    message_id = command.entry_id
    rejected = CommandRunResult(
        success=False, message_id=message_id, invocation_message_id=None, output="Tool not found",
        error="Tool not found", error_code="TOOL_NOT_FOUND", execution_time_ms=0,
    )
    assert await transcript.claim(command, rejected) == rejected
    assert await transcript.claim(command, None) == rejected
    record, = await store.list_messages(session_id="s1")
    await store.shutdown()
    payload = json.loads(record.payload_json)["command_result"]
    assert payload["invocation_text"] == "/ghost"
    assert "invocation_message_id" not in payload
    assert record.sequence_no == 1
    assert notifier.upserts == [("u1", "s1", message_id)]


@pytest.mark.asyncio
async def test_background_pending_message_publishes_a_manageable_handle_once(chat_surface) -> None:
    service, store, notifier = chat_surface

    message_id = service.allocate_message_id()
    await service.create_background_task_pending_message(
        task_id="task-1", message_id=message_id, user_id="u1",
        session_id="s1",
        title="/deep-scan",
        trigger_type="user_command",
        skill_name="deep-scan",
        invocation_text="/deep-scan",
    )

    record = store.messages[message_id]
    payload = json.loads(record.payload_json)
    assert record.message_kind == "background_task_pending"
    assert record.content_text == "[Background task] /deep-scan\n(running…)"
    assert payload["background_task_id"] == "task-1"
    assert store.bumped_sessions == ["s1"]
    assert notifier.upserts == [("u1", "s1", message_id)]


@pytest.mark.asyncio
@pytest.mark.parametrize("collision", ["turn", "message"])
async def test_opening_cannot_touch_another_accepted_turn_or_leave_a_partial_write(
    chat_surface, runtime_paths_with_schema, monkeypatch, collision,
) -> None:
    from magi_plugin_sdk.persistence_errors import PersistenceConflictError

    service, _, notifier = chat_surface
    reader = build_chat_reader(runtime_paths=runtime_paths_with_schema)
    store = SqliteChatRepository(db_path=str(runtime_paths_with_schema.chat_db_path))
    monkeypatch.setattr(surface_writes_module, "get_chat_store", lambda: store)
    emit = AsyncMock()
    monkeypatch.setattr(service, "_emit_bootstrap_notification", emit)
    try:
        target = await reader.acreate_new_session("visitor")
        accepted = await accept_chat_input(
            store, session_id="active", user_id="user", turn_id="first",
            message_text="Continue", created_at_ms=1_700_000_000_000,
        )
        original = await store.get_turn("first")
        if collision == "turn":
            assert await service.persist_bootstrap_assistant_message(
                session_id=target, user_id="visitor", turn_id="first", content="Welcome",
            ) is None
        else:
            monkeypatch.setattr(service, "allocate_message_id", lambda: accepted.message.message_id)
            with pytest.raises(PersistenceConflictError):
                await service.persist_bootstrap_assistant_message(
                    session_id=target, user_id="visitor", turn_id="greeting", content="Welcome",
                )
        assert await store.get_turn("first") == original
        assert await store.get_turn("greeting") is None
        assert await store.get_message(accepted.message.message_id) == accepted.message
        assert await store.get_history_version(target) == 0
        assert await store.list_messages(session_id=target) == []
        assert not notifier.upserts
        emit.assert_not_awaited()
    finally:
        reader.close()
        await store.shutdown()
