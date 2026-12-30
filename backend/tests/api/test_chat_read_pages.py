"""Public chat page contracts and bounded snapshot reads."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from unittest.mock import AsyncMock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from _shared.memory_events import correct_original
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers import messages, messages_content, messages_sessions
from magi_chat_storage.relational_read import pagination, session_summaries
from magi.core.chat_read_models import InvalidPageCursor, StalePageCursor
from test_messages_sessions import (
    _build_service,
    _init_chat_session_store,
    _insert_session,
    _insert_chat_message,
    _insert_chat_turn,
    _insert_trace_span,
    _insert_trace_turn,
)


@pytest.fixture
def reader(tmp_path):
    service = _build_service(tmp_path)
    _init_chat_session_store(service.repository.database.path)
    _insert_session(
        service.repository.database.path, session_id="chat", user_id="user", created_at=1, updated_at=1
    )
    yield service
    service.close()


@pytest.fixture
def client(reader, monkeypatch):
    monkeypatch.setattr(messages_content, "require_chat_read_service", lambda: reader)
    monkeypatch.setattr(messages_sessions, "require_chat_read_service", lambda: reader)
    app = FastAPI()
    app.include_router(
        _build_public_router(messages.user_messages_router, _PUBLIC_ROUTE_METHODS["messages"]),
        prefix="/api/messages",
    )
    with TestClient(app) as client:
        yield client


def seed_messages(reader, count, *, turn_id=None, start=0):
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.executemany(
            """INSERT INTO chat_messages(message_id,session_id,turn_id,user_id,role,message_kind,
               content_text,created_at_ms,sequence_no) VALUES (?,'chat',?,'user','user','user_text',?,1,1)""",
            [(f"message-{i:04}", turn_id, f"Message {i}") for i in range(start, start + count)],
        )


def test_public_history_pages_return_every_message_and_bound_queries(reader, client, monkeypatch):
    seed_messages(reader, 205)
    monkeypatch.setattr(
        type(reader.repository),
        "_query_chat_message_rows",
        lambda *_a, **_k: pytest.fail("Unbounded message query"),
    )
    monkeypatch.setattr(
        type(reader.repository), "_query_turn_rows", lambda *_a, **_k: pytest.fail("Unbounded turn query")
    )
    before = None
    ids = []
    pages = 0
    while True:
        params = {"user_id": "user", "session_id": "chat", "limit": 50}
        if before:
            params["before"] = before
        response = client.get("/api/messages/history", params=params)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["count"] <= 50
        assert data["not_modified"] is False
        assert [m["message_id"] for m in data["messages"]] == sorted(
            m["message_id"] for m in data["messages"]
        )
        ids.extend(m["message_id"] for m in data["messages"])
        pages += 1
        if not data["has_more"]:
            assert data["next_before"] is None
            break
        before = data["next_before"]
    assert pages == 5
    assert len(set(ids)) == len(ids) == 205
    assert set(ids) == {f"message-{i:04}" for i in range(205)}


def test_session_pages_return_all_sessions_and_reject_stale_or_foreign_cursor(reader, client):
    for index in range(205):
        _insert_session(
            reader.repository.database.path,
            session_id=f"session-{index:04}",
            user_id="user",
            created_at=1,
            updated_at=1,
        )
    first = client.get("/api/messages/sessions", params={"user_id": "user", "limit": 50}).json()
    revision = first["revision"]
    unchanged = client.get(
        "/api/messages/sessions", params={"user_id": "user", "known_revision": revision}
    ).json()
    assert unchanged["not_modified"] is True
    assert unchanged["sessions"] == []
    ids = [s["session_id"] for s in first["sessions"]]
    page = first
    while page["has_more"]:
        page = client.get(
            "/api/messages/sessions",
            params={"user_id": "user", "limit": 50, "before": page["next_before"]},
        ).json()
        ids.extend(s["session_id"] for s in page["sessions"])
    assert len(ids) == len(set(ids)) == 206
    assert ids == sorted(ids, reverse=True)
    foreign = client.get(
        "/api/messages/sessions", params={"user_id": "other", "before": first["next_before"]}
    )
    assert foreign.status_code == 400
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute("DELETE FROM chat_sessions WHERE session_id='session-0000'")
    stale = client.get(
        "/api/messages/sessions", params={"user_id": "user", "before": first["next_before"]}
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "stale_page_cursor"
    refreshed = client.get(
        "/api/messages/sessions", params={"user_id": "user", "known_revision": revision}
    ).json()
    assert refreshed["revision"] != revision
    assert refreshed["not_modified"] is False


def test_history_revision_is_per_session_and_invalidates_all_read_mutations(reader, monkeypatch):
    seed_messages(reader, 3)
    first = reader.get_history_page("user", "chat", 1)
    _insert_session(
        reader.repository.database.path, session_id="another", user_id="user", created_at=2, updated_at=2
    )
    _insert_chat_message(
        reader.repository.database.path,
        message_id="other",
        session_id="another",
        user_id="user",
        role="user",
        message_kind="user_text",
        content_text="Other",
        created_at_ms=2,
    )
    assert (
        reader.get_history_page("user", "chat", 1, first["next_before"])["revision"]
        == first["revision"]
    )
    monkeypatch.setattr(
        reader.repository,
        "_row_to_display_message",
        lambda *_a: pytest.fail("Conditional hit projected content"),
    )
    assert (
        reader.get_history_page("user", "chat", known_revision=first["revision"])["not_modified"]
        is True
    )
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute("UPDATE chat_messages SET label_json='{}' WHERE message_id='message-0000'")
    with pytest.raises(StalePageCursor):
        reader.get_history_page("user", "chat", 1, first["next_before"])
    with pytest.raises(InvalidPageCursor):
        reader.get_history_page("user", "another", 1, first["next_before"])


def test_exact_turn_lookup_keeps_user_anchor_beyond_last_page(reader):
    _insert_chat_turn(
        reader.repository.database.path,
        turn_id="turn",
        session_id="chat",
        user_id="user",
        status="completed",
        created_at_ms=1,
    )
    _insert_chat_message(
        reader.repository.database.path,
        message_id="accepted-user",
        session_id="chat",
        turn_id="turn",
        user_id="user",
        role="user",
        message_kind="user_text",
        content_text="Accepted",
        created_at_ms=1,
    )
    for i in range(55):
        _insert_chat_message(
            reader.repository.database.path,
            message_id=f"assistant-{i:03}",
            session_id="chat",
            turn_id="turn",
            user_id="user",
            role="assistant",
            message_kind="assistant_final",
            content_text="Reply",
            created_at_ms=2 + i,
        )
    seed_messages(reader, 210)
    page = reader.get_history_page("user", "chat", 10, turn_id="turn")
    assert page["count"] == 11
    assert page["messages"][0]["message_id"] == "accepted-user"
    assert page["messages"][0]["run_state"]["state"] == "completed"
    assert all(m["turn_id"] == "turn" for m in page["messages"])
    assert page["has_more"] is True
    with pytest.raises(InvalidPageCursor):
        reader.get_history_page("user", "chat", 10, page["next_before"])


def test_synthetic_status_appears_once_and_active_turns_bypass_conditional_hit(reader, monkeypatch):
    from magi.runtime_trace.chat_trace import provider as trace_provider

    monkeypatch.setattr(
        trace_provider,
        "get_chat_trace_read_service",
        lambda: SimpleNamespace(
            get_read_revision=lambda **_: "test:0",
            get_trace_summary=lambda **_: {"headline": "Working", "trace_available": True},
        ),
    )
    _insert_chat_turn(
        reader.repository.database.path,
        turn_id="turn",
        session_id="chat",
        user_id="user",
        status="running",
        created_at_ms=1,
    )
    seed_messages(reader, 5, turn_id="turn")
    page = reader.get_history_page("user", "chat", 2)
    revision = page["revision"]
    statuses = sum(m["kind"] == "status" for m in page["messages"])
    while page["has_more"]:
        page = reader.get_history_page("user", "chat", 2, page["next_before"])
        statuses += sum(m["kind"] == "status" for m in page["messages"])
    assert statuses == 1
    assert reader.get_history_page("user", "chat", known_revision=revision)["not_modified"] is False


def test_session_page_revision_and_rows_share_a_snapshot(reader, monkeypatch):
    original = session_summaries.read_revision

    def insert_after_revision(connection, user_id, scope):
        revision = original(connection, user_id, scope)
        _insert_session(
            reader.repository.database.path,
            user_id="user", session_id="newer", created_at=2, updated_at=2,
        )
        return revision

    with monkeypatch.context() as patch:
        patch.setattr(session_summaries, "read_revision", insert_after_revision)
        first = reader.list_session_page("user")
    assert [row["session_id"] for row in first["sessions"]] == ["chat"]
    second = reader.list_session_page("user", known_revision=first["revision"])
    assert [row["session_id"] for row in second["sessions"]] == ["newer", "chat"]
    assert second["revision"] != first["revision"]


def test_revision_and_page_share_a_database_snapshot(reader, monkeypatch):
    seed_messages(reader, 2)
    original = pagination.read_revision
    wrote = False

    def mutate_after_revision(conn, user_id, scope):
        nonlocal wrote
        revision = original(conn, user_id, scope)
        if not wrote:
            wrote = True
            seed_messages(reader, 1, start=2)
        return revision

    monkeypatch.setattr(pagination, "read_revision", mutate_after_revision)
    first = reader.get_history_page("user", "chat")
    assert first["count"] == 2
    second = reader.get_history_page("user", "chat", known_revision=first["revision"])
    assert second["count"] == 3
    assert second["not_modified"] is False
    assert second["revision"] != first["revision"]


def test_read_failures_are_unavailable_not_empty_success(reader, client):
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute("DROP TABLE chat_read_revisions")
    assert (
        client.get(
            "/api/messages/history", params={"user_id": "user", "session_id": "chat"}
        ).status_code
        == 503
    )
    assert client.get("/api/messages/sessions", params={"user_id": "user"}).status_code == 503


def test_older_user_page_does_not_invent_status_when_assistant_is_on_a_newer_page(
    reader, monkeypatch
):
    from magi.runtime_trace.chat_trace import provider as trace_provider

    monkeypatch.setattr(
        trace_provider,
        "get_chat_trace_read_service",
        lambda: SimpleNamespace(
            get_read_revision=lambda **_: "test:0",
            get_trace_summary=lambda **_: {"headline": "Completed", "trace_available": True},
        ),
    )
    _insert_chat_turn(
        reader.repository.database.path,
        turn_id="turn",
        session_id="chat",
        user_id="user",
        status="completed",
        created_at_ms=1,
    )
    _insert_chat_message(
        reader.repository.database.path,
        message_id="user",
        session_id="chat",
        turn_id="turn",
        user_id="user",
        role="user",
        message_kind="user_text",
        content_text="Question",
        created_at_ms=1,
    )
    _insert_chat_message(
        reader.repository.database.path,
        message_id="assistant",
        session_id="chat",
        turn_id="turn",
        user_id="user",
        role="assistant",
        message_kind="assistant_final",
        content_text="Answer",
        created_at_ms=2,
    )
    latest = reader.get_history_page("user", "chat", 1)
    older = reader.get_history_page("user", "chat", 1, latest["next_before"])
    assert [message["kind"] for message in latest["messages"]] == ["assistant"]
    assert [message["kind"] for message in older["messages"]] == ["user"]


def test_history_executes_a_bounded_keyset_query_and_skips_projection_on_unchanged_page(reader):
    seed_messages(reader, 205)
    statements = []
    reader.repository._get_conn()._connection.set_trace_callback(statements.append)
    page = reader.get_history_page("user", "chat", 20)
    selected = [sql for sql in statements if "SELECT * FROM chat_messages" in sql]
    assert len(selected) == 1
    assert "LIMIT 21" in selected[0]
    assert page["count"] == 20
    statements.clear()
    unchanged = reader.get_history_page("user", "chat", known_revision=page["revision"])
    assert unchanged["not_modified"] is True
    assert not any("FROM chat_messages" in sql for sql in statements)


def test_public_single_session_lookup_recovers_selection_outside_first_page(reader, client):
    for index in range(55):
        _insert_session(
            reader.repository.database.path,
            session_id=f"newer-{index:03}",
            user_id="user",
            created_at=index + 2,
            updated_at=index + 2,
        )
    recent = client.get("/api/messages/sessions", params={"user_id": "user", "limit": 50}).json()
    assert "chat" not in {item["session_id"] for item in recent["sessions"]}
    response = client.get("/api/messages/session/chat", params={"user_id": "user"})
    assert response.status_code == 200
    assert response.json()["session_id"] == "chat"
    assert set(response.json()) == set(reader.get_session_summary("user", "chat").to_dict())
    assert client.get("/api/messages/session/chat", params={"user_id": "other"}).status_code == 404
    assert (
        client.get("/api/messages/session/missing", params={"user_id": "user"}).status_code == 404
    )
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute("UPDATE chat_sessions SET deleted_at_ms=1 WHERE session_id='chat'")
        conn.execute("UPDATE chat_sessions SET archived_at_ms=1 WHERE session_id='newer-000'")
    assert client.get("/api/messages/session/chat", params={"user_id": "user"}).status_code == 404
    assert (
        client.get("/api/messages/session/newer-000", params={"user_id": "user"}).status_code == 404
    )


def test_public_single_session_lookup_reports_storage_errors(reader, client):
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute("DROP TABLE chat_sessions")
    assert client.get("/api/messages/session/chat", params={"user_id": "user"}).status_code == 503


def _seed_completed_turn(reader):
    _insert_chat_turn(
        reader.repository.database.path,
        turn_id="turn",
        session_id="chat",
        user_id="user",
        status="completed",
        created_at_ms=1,
    )
    _insert_chat_message(
        reader.repository.database.path,
        message_id="user",
        session_id="chat",
        turn_id="turn",
        user_id="user",
        role="user",
        message_kind="user_text",
        content_text="Question",
        created_at_ms=1,
    )
    _insert_chat_message(
        reader.repository.database.path,
        message_id="assistant",
        session_id="chat",
        turn_id="turn",
        user_id="user",
        role="assistant",
        message_kind="assistant_final",
        content_text="Answer",
        created_at_ms=2,
    )


def test_trace_change_during_projection_retries_before_publishing_revision(reader, monkeypatch):
    from magi.runtime_trace.chat_trace import provider as trace_provider

    _seed_completed_turn(reader)
    state = {"revision": "trace:1", "reads": 0}

    def summary(**_):
        state["reads"] += 1
        if state["reads"] == 1:
            state["revision"] = "trace:2"
            return {"headline": "Old trace", "trace_available": True}
        return {"headline": "New trace", "trace_available": True}

    monkeypatch.setattr(
        trace_provider,
        "get_chat_trace_read_service",
        lambda: SimpleNamespace(
            get_read_revision=lambda **_: state["revision"],
            get_trace_summary=summary,
        ),
    )
    result = reader.get_history_page("user", "chat")
    assert state["reads"] == 2
    assert result["revision"].endswith("|trace:2")
    assert result["messages"][-1]["trace_summary"]["headline"] == "New trace"


def test_continuous_trace_changes_fail_read_instead_of_caching_mixed_snapshot(reader, monkeypatch):
    from magi.runtime_trace.chat_trace import provider as trace_provider

    _seed_completed_turn(reader)
    state = {"revision": 0}

    def revision(**_):
        state["revision"] += 1
        return f"trace:{state['revision']}"

    monkeypatch.setattr(
        trace_provider,
        "get_chat_trace_read_service",
        lambda: SimpleNamespace(
            get_read_revision=revision,
            get_trace_summary=lambda **_: {"headline": "Changing", "trace_available": True},
        ),
    )
    with pytest.raises(RuntimeError, match="changed during history read"):
        reader.get_history_page("user", "chat")
    assert state["revision"] == 6


def test_late_persisted_trace_invalidates_completed_transcript_cache(reader):
    _seed_completed_turn(reader)
    first = reader.get_history_page("user", "chat", 1)
    assert first["messages"][0]["trace_available"] is False
    _insert_trace_turn(
        reader.trace_content._db_path,
        trace_id="trace-late",
        turn_id="turn",
        user_id="user",
        session_id="chat",
        status="completed",
        started_at_ms=1,
        ended_at_ms=2,
        created_at_ms=1,
        updated_at_ms=2,
    )
    _insert_trace_span(
        reader.trace_content._db_path,
        span_id="turn:late-span",
        trace_id="trace-late",
        turn_id="turn",
        parent_span_id="turn:turn",
        node_type="worker_dispatch",
        name="Late activity",
        status="completed",
        started_at_ms=1,
        ended_at_ms=2,
        duration_ms=1,
    )
    refreshed = reader.get_history_page("user", "chat", 1, known_revision=first["revision"])
    assert refreshed["not_modified"] is False
    assert refreshed["messages"][0]["trace_available"] is True
    assert refreshed["revision"] != first["revision"]
    unchanged = reader.get_history_page("user", "chat", known_revision=refreshed["revision"])
    assert unchanged["not_modified"] is True
    with pytest.raises(StalePageCursor):
        reader.get_history_page("user", "chat", 1, before=first["next_before"])
    _insert_trace_turn(
        reader.trace_content._db_path,
        trace_id="trace-other",
        turn_id="other-turn",
        user_id="user",
        session_id="another",
        status="completed",
        started_at_ms=1,
        ended_at_ms=2,
        created_at_ms=1,
        updated_at_ms=2,
    )
    assert (
        reader.get_history_page("user", "chat", known_revision=refreshed["revision"])[
            "not_modified"
        ]
        is True
    )
    assert refreshed["messages"][0]["trace_summary"]["headline"] == "Run completed"
    with sqlite3.connect(reader.trace_content._db_path) as db:
        db.execute(
            "UPDATE trace_turns SET status='failed', updated_at_ms=3 WHERE trace_id='trace-late'"
        )
    failed = reader.get_history_page("user", "chat", 1, known_revision=refreshed["revision"])
    assert failed["not_modified"] is False
    assert failed["revision"] != refreshed["revision"]
    assert failed["messages"][0]["trace_summary"]["headline"] == "Run failed"
    with pytest.raises(StalePageCursor):
        reader.get_history_page("user", "chat", 1, before=refreshed["next_before"])
    assert (
        reader.get_history_page("user", "chat", known_revision=failed["revision"])["not_modified"]
        is True
    )

@pytest.mark.parametrize("change", ["event", "correction", "swap", "unavailable", "race"])
def test_citations_recheck_memory_even_if_chat_revision_matches(
    reader, client, monkeypatch, runtime_paths_with_schema, change,
):
    event = {
        "event_id": "example", "user_id": "user", "l1_retrieval_scope": "fact_authoritative",
        "source": "browser", "event_type": "visit", "timestamp": 1,
    }
    db_path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(
        memory_db_path=str(db_path), memory_operation_epoch=lambda: 42, memory_clear_in_progress=lambda: False,
        l1=SimpleNamespace(fetch_events=AsyncMock(return_value=[event]), mutation_version=1), l3=None,
    )

    if change == "swap":
        asyncio.run(correct_original(db_path, "unrelated"))
    monkeypatch.setattr(messages_content, "get_unified_memory", lambda: memory)
    payload = {
        "recalled_memories": [{"feedback_ref": "event:example", "statement": "Secret title"}],
        "recalled_memory_summary": {"total_count": 1},
    }
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute(
            """INSERT INTO chat_messages(message_id, session_id, user_id, role, message_kind,
               content_text, created_at_ms, sequence_no, payload_json)
               VALUES ('answer', 'chat', 'user', 'assistant', 'assistant_final', 'Original reply', 1, 1, ?)""",
            (json.dumps(payload),),
        )
    params = {"user_id": "user", "session_id": "chat"}
    original = client.get("/api/messages/history", params=params).json()
    assert original["messages"][0]["payload"]["recalled_memories"] == payload["recalled_memories"]
    params["known_revision"] = original["revision"]
    assert len(original["revision"]) <= 128
    assert client.get("/api/messages/history", params=params).json()["not_modified"]
    if change == "event":
        memory.memory_operation_epoch = lambda: 43
        memory.l1.fetch_events.return_value = []
    elif change == "correction":
        asyncio.run(correct_original(db_path, "example"))
    elif change == "swap":
        with sqlite3.connect(db_path) as db:
            db.execute("UPDATE memory_correction_evidence_events SET event_id='example' WHERE event_id='unrelated'")
    elif change == "unavailable":
        memory.memory_db_path = str(db_path.with_name("missing.db"))
    else:
        read = reader.aget_history_page

        async def changed_during_read(*args, **kwargs):
            page = await read(*args, **kwargs)
            await correct_original(db_path, "example")
            return page

        monkeypatch.setattr(reader, "aget_history_page", changed_during_read)
        response = client.get("/api/messages/history", params=params)
        assert response.status_code == 409
        assert "Secret title" not in response.text
        return
    refreshed = client.get("/api/messages/history", params=params).json()
    assert not refreshed["not_modified"]
    assert refreshed["messages"][0]["content"] == "Original reply"
    assert "Secret title" not in json.dumps(refreshed)
    assert "recalled_memory_summary" not in json.dumps(refreshed)


@pytest.mark.parametrize("status", [
    "queued", "running", "cancelling", "detaching",
    "completed", "failed", "blocked", "partial", "uncertain", "cancelled", "interrupted", "merged",
    "discarded", "superseded",
])
@pytest.mark.asyncio
async def test_history_and_scoped_turn_agree_on_when_a_revision_is_stable(reader, status):
    _insert_chat_turn(
        reader.repository.database.path, turn_id="turn", session_id="chat",
        user_id="user", status=status, created_at_ms=1,
    )
    seed_messages(reader, 1, turn_id="turn")
    turn = await reader.aget_turn_snapshot("user", "chat", "turn")
    assert turn.state == status
    assert turn.terminal == (status not in {"queued", "running", "cancelling", "detaching"})
    page = await reader.aget_history_page("user", "chat")
    same = await reader.aget_history_page("user", "chat", known_revision=page["revision"])
    assert same["not_modified"] is turn.terminal


def test_control_projection_reads_the_bound_agent_without_starting_one(reader, client, monkeypatch):
    from magi.bootstrap import chat_storage
    from magi.agent.runtime.types import TaskAgentType
    from magi.chat.execution_controls import ActiveTurnControls
    from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim

    _insert_chat_turn(
        reader.repository.database.path, turn_id="turn", session_id="chat", user_id="user",
        run_disposition="root", status="running", run_id="branch", run_revision=4,
    )
    seed_messages(reader, 1, turn_id="turn")
    claim = ChatRunClaim(ChatInputOwner("chat", "user", ChatInputAttempt("turn", 1, 18)), "branch", 4)
    agents = {}
    manager = SimpleNamespace(get_agent=lambda kind, key: agents.get((kind, key)))
    runtime = SimpleNamespace(get_task_agent_manager=lambda: manager)
    monkeypatch.setattr(chat_storage, "get_optional_agent_runtime", lambda: runtime)
    monkeypatch.setattr(reader, "_control_reader", chat_storage._read_controls)

    def controls():
        response = client.get("/api/messages/history", params={"session_id": "chat", "user_id": "user"})
        assert response.status_code == 200
        messages = response.json()["messages"]
        assert [item["kind"] for item in messages] == ["user", "status"]
        return messages[1]["run_state"]["can_detach"]

    assert controls() is False
    agents[(TaskAgentType.CHAT, "chat")] = SimpleNamespace(
        current_session_controls=lambda _user, _session: ActiveTurnControls(claim, "detach_ready")
    )
    assert controls() is True
    agents.clear()
    assert controls() is False

    _insert_chat_message(
        reader.repository.database.path,
        message_id="interim", session_id="chat", turn_id="turn", user_id="user",
        role="assistant", message_kind="assistant_interim", content_text="Checking", created_at_ms=2,
    )
    agents[(TaskAgentType.CHAT, "chat")] = SimpleNamespace(
        current_session_controls=lambda _user, _session: ActiveTurnControls(claim, "cancel_only")
    )
    page = client.get(
        "/api/messages/history", params={"session_id": "chat", "user_id": "user", "turn_id": "turn", "limit": 1},
    )
    assert page.status_code == 200
    anchor, latest = page.json()["messages"]
    assert (anchor["message_kind"], latest["message_kind"]) == ("user_text", "assistant_interim")
    assert anchor["run_state"] == latest["run_state"]
    assert anchor["run_state"]["can_cancel"] is True
    assert anchor["run_state"]["can_detach"] is False


@pytest.mark.parametrize("kind", ["assistant_reaction", "unknown_kind"])
def test_only_display_messages_take_space_in_history_and_search(reader, client, kind: str) -> None:
    seed_messages(reader, 1)
    with sqlite3.connect(reader.repository.database.path) as conn:
        conn.execute(
            """INSERT INTO chat_messages(message_id,session_id,user_id,role,message_kind,
               content_text,created_at_ms,sequence_no) VALUES ('stray','chat','user','assistant',?,'Message 2',2,2)""",
            (kind,),
        )
    params = {"user_id": "user", "session_id": "chat", "limit": 1}
    page = client.get("/api/messages/history", params=params)
    assert page.status_code == 200
    assert [row["message_id"] for row in page.json()["messages"]] == ["message-0000"]
    assert page.json()["has_more"] is False
    assert [hit["message_id"] for hit in reader.search_messages("user", "Message")["hits"]] == ["message-0000"]
