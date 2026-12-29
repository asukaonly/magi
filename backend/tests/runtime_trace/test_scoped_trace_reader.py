"""Read one consistent, owner-scoped turn from the runtime database."""

import json
import sqlite3

import pytest

from _shared.db_schema import apply_chain_schema
from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService


_OWNER = {"user_id": "u", "session_id": "s"}
_SCOPE = {**_OWNER, "turn_id": "t"}


def test_empty_activity_read_never_creates_the_trace_store(tmp_path):
    path = tmp_path / "runtime_trace.db"
    assert ChatTraceReadService(db_path=path).get_turn_activity_map(**_OWNER) == {}
    assert not path.exists()


def test_foreign_detail_cannot_add_text_or_tokens_to_a_recorded_turn(tmp_path):
    path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", path)
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO trace_turns (
                trace_id, turn_id, user_id, session_id, status, mode, started_at_ms, created_at_ms, updated_at_ms
            ) VALUES ('trace', 't', 'u', 's', 'completed', 'agent_run', 1, 1, 1)
        """)
        for span, turn, preview in (("a", "t", "answer"), ("b", "other", "foreign span"), ("c", "t", "local")):
            db.execute("""
                INSERT INTO trace_spans (
                    span_id, trace_id, turn_id, node_type, name, status, result_preview,
                    started_at_ms, created_at_ms, updated_at_ms
                ) VALUES (?, 'trace', ?, 'llm_call', 'model', 'ok', ?, 2, 2, 2)
            """, (span, turn, preview))
        for span, turn, tokens, value in (("a", "t", 2, "input"), ("c", "other", 30, "foreign request")):
            db.execute("""
                INSERT INTO trace_llm_calls (
                    span_id, trace_id, turn_id, provider, model, input_tokens, request_preview
                ) VALUES (?, 'trace', ?, 'provider', 'model', ?, ?)
            """, (span, turn, tokens, value))
    view = ChatTraceReadService(db_path=path).get_trace_snapshot(**_SCOPE)
    assert view and "foreign" not in json.dumps(view.to_dict())
    assert view.summary.total_input_tokens == 2
    assert [node.id for node in view.root.children] == ["a", "c"]
    assert view.root.children[0].metadata["request_preview"] == "input"


@pytest.mark.parametrize(("column", "value"), [
    ("turn_id", "wrong"), ("session_id", "wrong"), ("user_id", "wrong"), ("user_id", None),
])
def test_mixed_journal_cannot_supply_an_outcome_or_fallback_to_a_different_turn(tmp_path, column, value):
    path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", path)
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO agent_run_manifests VALUES ('run', 't', 's', 'u', '{}', 1, 1)
        """)
        for seq, kind in ((1, "run_started"), (2, "run_failed")):
            db.execute("""
                INSERT INTO agent_run_events (
                    event_id, run_id, sequence, turn_id, session_id, user_id, event_type, payload_json, created_at_ms
                ) VALUES (?, 'run', ?, 't', 's', 'u', ?, ?, 1)
            """, (str(seq), seq, kind, json.dumps({"failure_reason": "foreign record"})))
        db.execute(f"UPDATE agent_run_events SET {column} = ? WHERE sequence = 2", (value,))
    service = ChatTraceReadService(db_path=path)
    assert service.get_trace_snapshot(**_SCOPE) is None
    assert service.get_turn_activity_map(**_OWNER) == {}


def test_one_view_never_combines_an_old_turn_with_new_detail(tmp_path, monkeypatch):
    from magi.runtime_trace.chat_trace.runtime_rows import TraceRows

    path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", path)
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute("""
            INSERT INTO trace_turns (
                trace_id, turn_id, user_id, session_id, status, mode, started_at_ms, created_at_ms, updated_at_ms
            ) VALUES ('trace', 't', 'u', 's', 'running', 'agent_run', 1, 1, 1)
        """)

    turn = TraceRows.turn

    def complete_after_read(rows, turn_id):
        row = turn(rows, turn_id)
        assert rows.db.execute("PRAGMA query_only").fetchone()[0] == 1
        with sqlite3.connect(path) as writer:
            writer.execute("UPDATE trace_turns SET status = 'partial' WHERE turn_id = 't'")
            writer.execute("""
                INSERT INTO trace_spans (
                    span_id, trace_id, turn_id, node_type, name, status, started_at_ms, created_at_ms, updated_at_ms
                ) VALUES ('answer', 'trace', 't', 'response_emit', 'reply', 'completed', 2, 2, 2)
            """)
        return row

    service = ChatTraceReadService(db_path=path)
    with monkeypatch.context() as patch:
        patch.setattr(TraceRows, "turn", complete_after_read)
        first = service.get_trace_snapshot(**_SCOPE)
    assert first and first.summary.status == "running" and not first.root.children
    second = service.get_trace_snapshot(**_SCOPE)
    assert second and second.summary.status == "partial"
    assert [child.id for child in second.root.children] == ["answer"]


def test_recorded_run_identity_beats_a_later_journal_for_the_same_turn(tmp_path):
    path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", path)
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO trace_turns (
                trace_id, turn_id, user_id, session_id, run_id, status, mode, started_at_ms, created_at_ms, updated_at_ms
            ) VALUES ('trace', 't', 'u', 's', 'selected', 'running', 'agent_run', 1, 1, 1)
        """)
        for key, time, kind in (("selected", 2, "run_cancelled"), ("later", 3, "run_failed")):
            db.execute("INSERT INTO agent_run_manifests VALUES (?, 't', 's', 'u', '{}', ?, ?)", (key, time, time))
            db.execute("""
                INSERT INTO agent_run_events (
                    event_id, run_id, sequence, turn_id, session_id, user_id, event_type, payload_json, created_at_ms
                ) VALUES (?, ?, 1, 't', 's', 'u', ?, '{}', ?)
            """, (key, key, kind, time))

    view = ChatTraceReadService(db_path=path).get_trace_snapshot(**_SCOPE)
    assert view and view.root.metadata["run_id"] == "selected"
    assert view.summary.status == "cancelled"


def test_recorded_turn_without_a_confirmed_model_step_cannot_borrow_an_input(tmp_path):
    from magi.runtime_trace.context_sent import ModelInputRef, get_context_sent_store

    path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", path)
    with sqlite3.connect(path) as db:
        db.execute("""
            INSERT INTO trace_turns (
                trace_id, turn_id, user_id, session_id, status, mode, started_at_ms, created_at_ms, updated_at_ms
            ) VALUES ('trace', 't', 'u', 's', 'completed', 'agent_run', 1, 1, 1)
        """)
    store = get_context_sent_store()
    try:
        store.record(ModelInputRef("u", "s", "t", "run", "call"), {"provider": "stale"})
        view = ChatTraceReadService(db_path=path).get_trace_snapshot(**_SCOPE)
        assert view and "context_sent" not in view.to_dict()
    finally:
        store.clear()


def test_only_the_last_model_step_can_supply_a_preview():
    from dataclasses import replace

    from magi.runtime_trace.chat_trace.run_event_projection import project_run_events
    from magi.runtime_trace.context_sent import ContextSentStore, ModelInputRef
    from magi.runtime_trace.run_events import AgentRunEvent, AgentRunEventType

    first = ModelInputRef("u", "s", "t", "run", "first")
    second = replace(first, span_id="second")
    cache = ContextSentStore(max_entries=2)
    notes = {"recalled_memory_items": ["private"]}
    cache.record(first, notes)
    notes["recalled_memory_items"].clear()
    assert cache.get(first) == {"recalled_memory_items": ["private"]}
    for field in ("user_id", "session_id", "turn_id", "run_id", "span_id"):
        with pytest.raises(ValueError):
            replace(first, **{field: ""})
        assert cache.get(replace(first, **{field: "other"})) is None

    def event(seq, span_id):
        return AgentRunEvent(
            **_SCOPE, event_id=str(seq), sequence=seq, run_id="run", step_index=seq, created_at_ms=seq,
            event_type=AgentRunEventType.MODEL_OUTPUT, payload={"llm_trace": {"span_id": span_id}},
        )

    for last in ("first", None):
        view = project_run_events([event(1, "first"), event(2, last)], **_SCOPE)
        assert view and view.last_model_input() is None
    view = project_run_events([event(1, "first"), event(2, "second")], **_SCOPE)
    assert view and view.last_model_input() == second
    assert cache.get(second) is None
    cache.record(second, {"recalled_memory_items": []})
    assert cache.get(second) == {"recalled_memory_items": []}
    cache.record(replace(first, span_id="third"), {})
    assert cache.get(first) is None
