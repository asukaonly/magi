"""End-to-end: a tool invocation should land L4 procedural memory rows."""
from __future__ import annotations

from _shared.capability_tools import bind_fake_registry
from _shared.memory_stores import build_memory_store
import asyncio
import json
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from unittest.mock import MagicMock

import pytest

from magi.core.tool_context import ToolExecutionContext
from magi.agent.execution.tool_invocation_service import (
    InvocationContext, ToolCall, ToolInvocationService,
)
from magi.core.container import get_container
from magi.events.in_memory_backend import InMemoryMessageBusBackend
from magi.events.domain_payloads import TaskContext
from magi.memory.subscribers.memory_ingestion_subscriber import MemoryIngestionSubscriber
from magi_plugin_sdk.tools import ToolResult


@pytest.mark.asyncio
async def test_tool_invocation_lands_in_l4():
    bus = InMemoryMessageBusBackend()
    await bus.start()
    # Override the container INSTANCE: class-level overrides don't reach
    # the already-created singleton (providers are copied at instantiation).
    get_container().message_bus.override(bus)

    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)

    store = build_memory_store(
        l1_db_path=str(base / "l1_events.db"),
        memory_db_path=str(base / "memory.db"),
        persist_dir=str(base / "memories"),
        l2_batch_flush_interval_seconds=0,
    )
    await store.initialize()
    bus.bind_memory_operation_epoch(store.memory_operation_epoch)

    subscriber = MemoryIngestionSubscriber(event_bus=bus, unified_memory=store)
    await subscriber.start()

    try:
        fake_registry = MagicMock()
        bind_fake_registry(fake_registry)
        schema = fake_registry.get_tool.return_value.get_schema.return_value
        schema.effect_class = schema.effect_replay_policy = "read_only"

        async def fake_execute(name, args, ctx):
            return ToolResult(success=True, data="hello", execution_time=0.01)

        fake_registry.execute = fake_execute

        from magi.events.events import EventTypes

        published = []

        async def capture(event):
            published.append(event)

        await bus.subscribe(EventTypes.SPAN_COMPLETED, capture)
        service = ToolInvocationService(fake_registry)

        await service.invoke(
            ToolCall(name="shell", args={"cmd": "echo hi"}),
            InvocationContext(
                tool_category="external_tool",
                task_context=TaskContext("sess-1", "turn-1", None, "user-1"),
                execution_context=ToolExecutionContext(agent_id="test-agent", workspace="."),
            ),
        )

        # Wait for publication, bus consumption, then subscriber-owned persistence.
        await asyncio.wait_for(bus._queue.join(), timeout=2)
        await subscriber.drain()

        tool_events = [event for event in published if event.data.node_type == "tool_invocation"]
        assert len(tool_events) == 1
        await bus.publish(tool_events[0])
        await asyncio.wait_for(bus._queue.join(), timeout=2)
        await subscriber.drain()
        db_path = base / "memory.db"
        conn = sqlite3.connect(str(db_path))
        try:
            skills = conn.execute(
                "SELECT skill_id,skill_name,skill_category,total_attempts,success_count,failure_count,source_event_ids FROM procedural_skills"
            ).fetchall()
            traces = conn.execute(
                "SELECT skill_id,event_id,turn_id,success,input_summary,output_summary FROM l4_execution_traces"
            ).fetchall()
        finally:
            conn.close()

        assert len(skills) == 1 and len(traces) == 1
        skill_id, name, category, attempts, successes, failures, sources = skills[0]
        assert (name, category, attempts, successes, failures) == ("shell", "tool", 1, 1, 0)
        assert json.loads(sources) == [tool_events[0].event_id]
        assert traces[0][:4] == (skill_id, tool_events[0].event_id, "turn-1", 1)
        assert "echo hi" in traces[0][4]
        assert traces[0][5] == "hello"

    finally:
        await subscriber.stop()
        await store.shutdown()
        await bus.stop()
        get_container().message_bus.reset_override()
        tmp.cleanup()


@pytest.mark.asyncio
async def test_failed_tool_invocation_also_lands_with_failure_flag():
    bus = InMemoryMessageBusBackend()
    await bus.start()
    # Override the container INSTANCE: class-level overrides don't reach
    # the already-created singleton (providers are copied at instantiation).
    get_container().message_bus.override(bus)

    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)

    store = build_memory_store(
        l1_db_path=str(base / "l1_events.db"),
        memory_db_path=str(base / "memory.db"),
        persist_dir=str(base / "memories"),
        l2_batch_flush_interval_seconds=0,
    )
    await store.initialize()
    bus.bind_memory_operation_epoch(store.memory_operation_epoch)

    subscriber = MemoryIngestionSubscriber(event_bus=bus, unified_memory=store)
    await subscriber.start()

    fake_registry = MagicMock()
    bind_fake_registry(fake_registry)
    schema = fake_registry.get_tool.return_value.get_schema.return_value
    schema.effect_class = schema.effect_replay_policy = "read_only"

    async def fake_execute_fail(name, args, ctx):
        return ToolResult(success=False, error="kaboom", error_code="X1", execution_time=0.001)

    fake_registry.execute = fake_execute_fail

    service = ToolInvocationService(fake_registry)

    await service.invoke(
        ToolCall(name="bad_tool", args={}),
        InvocationContext(
            tool_category="external_tool",
            task_context=TaskContext("sess-2", "turn-2", None, "user-2"),
            execution_context=ToolExecutionContext(agent_id="test-agent", workspace="."),
        ),
    )

    await asyncio.wait_for(bus._queue.join(), timeout=2)
    await subscriber.drain()

    conn = sqlite3.connect(str(base / "memory.db"))
    try:
        rows = conn.execute(
            "SELECT skill_name, failure_count, total_attempts FROM procedural_skills"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) >= 1
    skill_name, failure_count, total_attempts = rows[0]
    assert skill_name == "bad_tool"
    assert failure_count >= 1
    assert total_attempts >= 1

    await subscriber.stop()
    await store.shutdown()
    await bus.stop()
    get_container().message_bus.reset_override()
    tmp.cleanup()


@pytest.mark.asyncio
async def test_normalized_task_completion_lands_in_l4(tmp_path):
    from magi.events.events import Event, EventTypes
    from magi.memory.event_contracts import normalize_runtime_event

    store = build_memory_store(
        l1_db_path=str(tmp_path / "l1_events.db"),
        memory_db_path=str(tmp_path / "memory.db"),
        persist_dir=str(tmp_path / "memories"),
        l2_batch_flush_interval_seconds=0,
    )
    await store.initialize()
    try:
        event = normalize_runtime_event(Event(
            type=EventTypes.TASK_COMPLETED,
            data={"task_id": "orch-1", "content": "ok", "user_id": "u", "session_id": "s", "turn_id": "t"},
            source="worker",
        ))
        await store.ingest_event(event)
        with closing(sqlite3.connect(tmp_path / "memory.db")) as conn:
            rows = conn.execute(
                "SELECT s.skill_name,s.skill_category,s.source_event_ids,t.event_id,t.turn_id,"
                "t.success,t.output_summary,t.task_context FROM procedural_skills s "
                "JOIN l4_execution_traces t ON t.skill_id=s.skill_id WHERE s.skill_category='workflow'"
            ).fetchall()

        assert len(rows) == 1
        name, category, sources, event_id, turn_id, success, summary, task_id = rows[0]
        assert (name, category, event_id, turn_id, success, summary, task_id) == (
            "orch-1",
            "workflow",
            event.event_id,
            "t",
            1,
            "ok",
            "orch-1",
        )
        assert json.loads(sources) == [event.event_id]
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "failed", "exception", "cancelled"])
async def test_skill_execution_has_one_source_for_trace_and_procedural_memory(tmp_path, outcome):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from dependency_injector import providers

    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall as RequestedCall
    from magi.agent.execution.instructions import RunInstructions
    from magi.events.events import EventTypes
    from magi.skills.schema import SkillMetadata, SkillResult
    from magi.tools.registry import ToolRegistry

    bus = InMemoryMessageBusBackend(num_workers=1)
    store = build_memory_store(
        l1_db_path=str(tmp_path / "l1.db"), memory_db_path=str(tmp_path / "memory.db"),
        persist_dir=str(tmp_path / "memories"), enable_l2=False, enable_l3=False,
    )
    await store.initialize(start_workers=False)
    bus.bind_memory_operation_epoch(store.memory_operation_epoch)
    await bus.start()
    subscriber = MemoryIngestionSubscriber(event_bus=bus, unified_memory=store)
    await subscriber.start()
    registry = ToolRegistry()
    registry.register_skill_index({"demo": SkillMetadata(name="demo", description="Demo", directory=tmp_path)})
    ok = outcome == "success"
    run = AsyncMock(
        side_effect={"exception": RuntimeError("offline"), "cancelled": asyncio.CancelledError()}.get(outcome),
        return_value=SkillResult(
            success=ok, content="done" if ok else "", error=None if ok else "offline",
            metadata={"fork_mode": True, "allowed_tools": ["read"]},
        ),
    )
    agent = FunctionCallingOrchestrator(
        llm_adapter=SimpleNamespace(), tool_registry=registry,
        skill_runner=SimpleNamespace(execute=run), permission_gateway=AllowAllPermissionGateway(),
    )
    try:
        bus.publish = MagicMock(wraps=bus.publish)
        with get_container().message_bus.override(providers.Object(bus)):
            call = agent._execute_tool_call(
                tool_call=RequestedCall(id="skill-id", name="skill_demo", arguments={"topic": "private"}),
                instructions=RunInstructions("demo"), user_id="u", session_id="s", turn_id="t",
                execution_preset="chat", execution_agent_id="agent", run_id="r",
                execution_workspace=str(tmp_path),
            )
            if outcome == "cancelled":
                with pytest.raises(asyncio.CancelledError):
                    await call
            else:
                result = await call
                assert result.success is ok
        run.assert_awaited_once()
        await asyncio.wait_for(bus._queue.join(), timeout=2)
        await subscriber.drain()
        events = [call.args[0] for call in bus.publish.call_args_list]
        assert [event.type for event in events] == [EventTypes.SPAN_COMPLETED]
        event, = events
        assert event.data.node_type == "skill_call"
        assert event.data.status == {"success": "ok", "cancelled": "cancelled"}.get(outcome, "error")
        if outcome in ("success", "failed"):
            assert event.data.attributes["fork_mode"] is True
            assert event.data.attributes["allowed_tools"] == ["read"]
        assert "private" not in str(event.data.attributes)
        assert subscriber.statistics()["l4_skills_updated"] == 1
        with closing(sqlite3.connect(tmp_path / "memory.db")) as sql:
            row, = sql.execute(
                "SELECT s.skill_name, t.turn_id, t.event_id, t.success, t.error_summary "
                "FROM procedural_skills s JOIN l4_execution_traces t ON t.skill_id=s.skill_id"
            ).fetchall()
        assert row == ("skill:demo", "t", event.event_id, int(ok), None if ok or outcome == "cancelled" else "offline")
    finally:
        await subscriber.stop()
        await bus.stop()
        await store.shutdown()
