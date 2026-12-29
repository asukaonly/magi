"""Scoped asynchronous reads across run journals and recorded turn spans."""

import sqlite3

import pytest

from _shared.capability_tools import invoke_tool
from _shared.db_schema import apply_chain_schema
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.core.tool_context import ToolExecutionContext
from magi.runtime_trace.chat_trace import read_service
from magi.tools.builtin.trace_query_tool import TraceQueryTool


@pytest.mark.asyncio
async def test_trace_tool_selects_one_turn_without_replaying_private_session_payloads(tmp_path, monkeypatch):
    path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", path)
    with sqlite3.connect(path) as db:
        for turn, user, session, start, updated in (
            ("older", "owner", "s", 10, 99),
            ("current", "owner", "s", 30, 31),
            ("foreign", "other", "s", 29, 32),
            ("other-session", "owner", "elsewhere", 28, 35),
            ("later", "owner", "s", 40, 42),
        ):
            db.execute(
                """INSERT INTO trace_turns (
                    trace_id, turn_id, user_id, session_id, status, mode, started_at_ms, created_at_ms, updated_at_ms
                ) VALUES (?, ?, ?, ?, 'completed', 'agent_loop', ?, ?, ?)""",
                ("trace-" + turn, turn, user, session, start, start, updated),
            )
        for turn, started in (("journal", 20), ("empty", 24)):
            db.execute(
                """INSERT INTO agent_run_manifests (
                    run_id, turn_id, user_id, session_id, manifest_json, created_at_ms, updated_at_ms
                ) VALUES (?, ?, 'owner', 's', '{}', ?, ?)""",
                (turn, turn, started, started),
            )
        db.execute(
            """INSERT INTO agent_run_events (
                event_id, run_id, sequence, turn_id, session_id, user_id, event_type, payload_json, created_at_ms
            ) VALUES ('event', 'journal', 1, 'journal', 's', 'owner', 'run_started', '{}', 20)"""
        )

    reader = read_service.ChatTraceReadService()
    reader._runtime_trace_db_path = path
    monkeypatch.setattr(read_service, "get_chat_trace_read_service", lambda: reader)

    def unrelated(*args, **kwargs):
        raise AssertionError("Trace tools must not read session summaries or model input")

    monkeypatch.setattr(read_service, "get_context_sent_store", unrelated)
    monkeypatch.setattr(reader, "get_turn_activity_map", unrelated)
    scope = {"user_id": "owner", "session_id": "s"}
    assert await reader.latest_turn_id(**scope, before_turn_id="older") is None
    assert await reader.latest_turn_id(**scope, before_turn_id="current") == "journal"
    assert await reader.latest_turn_id(**scope, before_turn_id="journal") == "older"
    assert await reader.latest_turn_id(**scope, before_turn_id=None) == "later"
    host = ToolExecutionContext(
        agent_id="chat", capabilities=build_tool_capabilities(), env_vars={**scope, "turn_id": "journal"},
    )
    result = await invoke_tool(TraceQueryTool(), {"query": "previous"}, host)
    assert result.success and result.data["trace"]["turn_id"] == "older"
    host.env_vars["turn_id"] = "older"
    first = await invoke_tool(TraceQueryTool(), {"query": "previous"}, host)
    assert not first.success and first.error_code == "TRACE_NOT_FOUND"
    host.env_vars.pop("turn_id")
    missing = await invoke_tool(TraceQueryTool(), {"query": "current", "scope": "current_turn"}, host)
    assert not missing.success and missing.error_code == "TRACE_NOT_FOUND"
    foreign = await invoke_tool(TraceQueryTool(), {"query": "show", "turn_id": "foreign"}, host)
    assert not foreign.success and foreign.error_code == "TRACE_NOT_FOUND"
