"""The same visible sessions and summaries reach each relational read surface."""

from dataclasses import replace
from typing import NoReturn

import pytest

from _shared.chat_stores import build_chat_reader
from _shared.db_schema import apply_chain_schema
from _shared.mysql_fixtures import mysql_chat as mysql_chat, mysql_chat_reader as mysql_chat_reader

from magi.chat.contracts import ChatSessionRecord
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.utils.runtime import RuntimePaths
from magi_chat_storage.relational_read.session_summaries import SessionSummaryReader


def test_absent_database_preserves_session_read_contracts():
    def unexpected_open() -> NoReturn:
        pytest.fail("Missing storage should never open a connection")

    summaries = SessionSummaryReader(lambda: False, unexpected_open)
    assert summaries.get("user", "chat") is None
    assert summaries.get_batch("user", ["chat"]) == {}
    assert summaries.list_recent("user", 30) == []
    with pytest.raises(RuntimeError, match="Chat storage is unavailable"):
        summaries.page("user", 30, None, None)


async def _check_visible_summaries(store, reader) -> None:
    first = ChatSessionRecord(
        session_id="a", user_id="alice", title="First", title_overridden=True,
        summary="", created_at_ms=100, updated_at_ms=100, last_message_at_ms=90,
        last_user_message_at_ms=80, last_message_preview="answer",
        last_user_message_preview="question", message_count=2, workspace_path="/work",
        history_version=3, archived_at_ms=None, deleted_at_ms=None,
    )
    records = (
        first,
        replace(first, session_id="b", title="Second"),
        replace(first, session_id="archived", archived_at_ms=500),
        replace(first, session_id="deleted", deleted_at_ms=500),
        replace(first, session_id="foreign", user_id="bob"),
    )
    for record in records:
        await store.upsert_session(record)

    ids = [record.session_id for record in records]
    batch = await reader.aget_session_summaries_batch("alice", [*ids, "missing", " a "])
    recent = await reader.alist_sessions("alice")
    assert set(batch) == {summary.session_id for summary in recent} == {"a", "b"}
    assert all(batch[summary.session_id] == summary for summary in recent)
    for session_id in ids:
        assert await reader.aget_session_summary("alice", session_id) == batch.get(session_id)

    page = await reader.alist_session_page("alice", limit=1)
    assert page["sessions"] == [batch["b"].to_dict()]
    assert page["has_more"]
    next_page = await reader.alist_session_page("alice", limit=1, before=page["next_before"])
    assert next_page["sessions"] == [batch["a"].to_dict()]
    assert next_page["revision"] == page["revision"]
    assert not next_page["has_more"]


async def test_sqlite_session_summaries_share_visibility_and_projection(tmp_path):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    reader = build_chat_reader(runtime_paths=paths)
    try:
        await _check_visible_summaries(store, reader)
    finally:
        reader.close()
        await store.shutdown()


async def test_mysql_session_summaries_share_visibility_and_projection(mysql_chat, mysql_chat_reader):
    await _check_visible_summaries(mysql_chat[0], mysql_chat_reader)
