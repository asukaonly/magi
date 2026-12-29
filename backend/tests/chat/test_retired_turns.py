"""Destructive chat operations retire scoped history and its identities."""

import asyncio
from dataclasses import replace

import pytest

from _shared.chat_inputs import accept_chat_input
from _shared.chat_stores import build_chat_reader
from magi.chat.storage.sqlite_store import SqliteChatRepository
from _shared.db_schema import apply_chain_schema
from magi.chat.errors import ChatMessageConflictError, ChatTurnConflictError
from magi.utils.runtime import RuntimePaths
from _shared.mysql_fixtures import create_turn, mysql_chat as mysql_chat, mysql_chat_reader as mysql_chat_reader


@pytest.fixture
def chat_owners(tmp_path):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    reader = build_chat_reader(runtime_paths=paths)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    yield store, reader
    reader.close()


async def assert_retirement(store, reader, operation):
    accepted = await create_turn(store)
    if operation == "history":
        await reader.aclear_conversation_history("u1", "s1")
    elif operation == "message":
        assert await reader.aforget_message_artifacts("u1", "s1", accepted.message.message_id)
    elif operation == "session":
        await reader.adelete_session("u1", "s1")
    else:
        await reader.aclear_all_sessions()
        assert await reader.acomplete_global_clear()
    await store.shutdown()
    await store.initialize()
    with pytest.raises(ChatTurnConflictError):
        await create_turn(store)
    with pytest.raises(ChatTurnConflictError, match="permanently cleared"):
        await store.commit_bootstrap_opening(
            session_id="s1", user_id="u1", turn_id="t1", message_id="opening", content="Hello", created_at_ms=201,
        )
    with pytest.raises(ChatTurnConflictError, match="permanently cleared"):
        await store.append_message(replace(accepted.message, message_id="new-id-after-clear"))
    assert (await create_turn(store, session="fresh-session", turn="fresh-turn")).created


@pytest.mark.parametrize("operation", ["history", "message", "session", "global"])
async def test_sqlite_retirement(chat_owners, operation):
    await assert_retirement(*chat_owners, operation)


@pytest.mark.parametrize("operation", ["history", "message", "session", "global"])
async def test_mysql_retirement(mysql_chat, mysql_chat_reader, operation):
    await assert_retirement(mysql_chat[0], mysql_chat_reader, operation)


async def assert_snapshot_preserves_new_turn(store, reader):
    old = await create_turn(store)
    new = await create_turn(store, turn="t2")
    await reader.aclear_conversation_history_snapshot("u1", "s1", [old.message.message_id], ["t1"])
    with pytest.raises(ChatTurnConflictError):
        await create_turn(store)
    retry = await create_turn(store, turn="t2")
    assert not retry.created and retry.message.message_id == new.message.message_id


async def test_sqlite_snapshot_preserves_new_turn(chat_owners):
    await assert_snapshot_preserves_new_turn(*chat_owners)


async def test_mysql_snapshot_preserves_new_turn(mysql_chat, mysql_chat_reader):
    await assert_snapshot_preserves_new_turn(mysql_chat[0], mysql_chat_reader)


async def assert_session_cleanup_revisions(store, reader):
    owners = {"selected": "alice", "sibling": "alice", "other": "bob"}
    for session_id, user_id in owners.items():
        await accept_chat_input(store,
            session_id=session_id,
            user_id=user_id,
            turn_id=f"turn-{session_id}",
            message_text=f"Note from {session_id}",
            message_payload={"description": f"Details from {session_id}"},
            persona_id="persona",
            created_at_ms=100,
        )

    def history_versions():
        rows = reader.repository._get_conn().execute(
            "SELECT session_id, history_version FROM chat_sessions"
        ).fetchall()
        return {row["session_id"]: row["history_version"] for row in rows}

    def message_state(session_id):
        row = reader.repository._get_conn().execute(
            "SELECT content_text, payload_json, persona_id, is_visible "
            "FROM chat_messages WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return row["content_text"], row["payload_json"], row["persona_id"], row["is_visible"]

    repo = reader.repository
    before = history_versions()
    messages = {session_id: message_state(session_id) for session_id in owners}
    redacted = ("", "{}", None, 0)
    for session_id, (content, payload, persona, visible) in messages.items():
        assert content == f"Note from {session_id}"
        assert f"Details from {session_id}" in payload
        assert (persona, visible) == ("persona", 1)
    assert repo.prepare_session_cleanup("alice", "selected") is not None
    selected_only = {**before, "selected": before["selected"] + 1}
    assert history_versions() == selected_only
    assert reader.get_session_summary("alice", "selected") is None
    assert reader.get_session_summary("alice", "sibling") is not None
    assert reader.get_session_summary("bob", "other") is not None
    assert message_state("selected") == redacted
    assert message_state("sibling") == messages["sibling"]
    assert message_state("other") == messages["other"]

    assert repo.prepare_session_cleanup("alice", "selected") is not None
    assert history_versions() == selected_only
    assert repo.prepare_global_cleanup().removed_count == 2
    fully_cleared = {session_id: version + 1 for session_id, version in before.items()}
    assert history_versions() == fully_cleared
    assert all(message_state(session_id) == redacted for session_id in owners)

    assert repo.prepare_global_cleanup().removed_count == 2
    assert history_versions() == fully_cleared


async def test_sqlite_session_cleanup_revisions(chat_owners):
    await assert_session_cleanup_revisions(*chat_owners)


async def test_mysql_session_cleanup_revisions(mysql_chat, mysql_chat_reader):
    await assert_session_cleanup_revisions(mysql_chat[0], mysql_chat_reader)


async def assert_bound_claim(store, reader):
    accepted = await create_turn(store)
    record = replace(accepted.message, message_id="command-attempt", message_kind="command_invocation",
                     turn_id="command", content_text="/review", created_at_ms=150, payload_json="{}")
    binding = dict(user_id="u1", session_id="s1", message_id=record.message_id, workspace_path=None)
    assert await store.read_session_message(**binding) is None
    before = await store.get_history_version("s1")
    claims = await asyncio.gather(*(
        store.append_session_message_once(replace(record, created_at_ms=150 + n), workspace_path=None)
        for n in range(6)
    ))
    assert sum(created for _, created in claims) == 1
    assert await store.get_history_version("s1") == before + 1
    first = await store.read_session_message(**binding)
    assert first and all(row == first for row, _ in claims)
    await store.shutdown()
    await store.initialize()
    assert await store.append_session_message_once(
        replace(record, content_text="/changed"), workspace_path=None
    ) == (first, False)
    for changes in ({"user_id": "u2"}, {"session_id": "s2"}, {"workspace_path": "different"}):
        with pytest.raises(ChatMessageConflictError):
            await store.read_session_message(**{**binding, **changes})
    with pytest.raises(ChatMessageConflictError):
        await store.append_session_message_once(record, workspace_path="different")
    await reader.aclear_conversation_history("u1", "s1")
    with pytest.raises((ChatMessageConflictError, ChatTurnConflictError)):
        await store.append_session_message_once(record, workspace_path=None)


async def test_bound_message_claim_has_one_owner_and_survives_restart(chat_owners):
    await assert_bound_claim(*chat_owners)


async def test_mysql_bound_message_claim(mysql_chat, mysql_chat_reader):
    await assert_bound_claim(mysql_chat[0], mysql_chat_reader)
