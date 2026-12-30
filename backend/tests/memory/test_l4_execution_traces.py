"""Tests for L4 execution traces recording and pruning."""
from __future__ import annotations

from itertools import count
from types import SimpleNamespace
from typing import Any

import pytest

from _shared.memory_events import projected_event
from magi.events.events import EventLevel, EventTypes
from magi.memory.event_contracts import MemoryEvent
from magi.memory.l4.procedural_memory import L4ProceduralMemoryStore


def _make_action_event(
    action_type: str = "test.action",
    success: bool = True,
    *,
    metadata: dict[str, Any] | None = None,
    turn_id: str | None = None,
    task_id: str | None = None,
) -> MemoryEvent:
    return projected_event(
        event_type=EventTypes.ACTION_EXECUTED,
        source="worker",
        source_item_id=action_type,
        turn_id=turn_id,
        task_id=task_id,
        content=action_type,
        author_type="tool",
        content_type="tool_result",
        level=EventLevel.INFO if success else EventLevel.ERROR,
        metadata_json=metadata,
    )


@pytest.fixture
async def store(tmp_path, monkeypatch):
    from magi.memory.l4.traces import store as trace_storage

    clock = count(1000)
    monkeypatch.setattr(trace_storage, "time", SimpleNamespace(time=lambda: float(next(clock))))
    s = L4ProceduralMemoryStore(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    await s.initialize()
    yield s


class TestExecutionTraceRecording:
    @pytest.mark.asyncio
    async def test_recorded_executions_keep_exact_identity_and_outcome_counts(self, store):
        events = [_make_action_event("web_search", success=(index % 2 == 0)) for index in range(5)]
        for index, event in enumerate(events):
            skill_id = await store.record_memory_event(event)
            assert skill_id is not None
            if index in (0, 2):
                skill = await store.get_skill(skill_name="web_search", skill_category="tool")
                assert skill["total_attempts"] == index + 1
        await store.record_memory_event(events[2])
        skill = await store.get_skill(skill_name="web_search", skill_category="tool")
        assert (
            skill["total_attempts"],
            skill["success_count"],
            skill["failure_count"],
        ) == (5, 3, 2)
        traces = await store.get_recent_traces(skill_id)
        assert [(row["event_id"], row["skill_id"], row["success"]) for row in traces] == [
            (events[index].event_id, skill_id, index % 2 == 0) for index in [4, 3, 2, 1, 0]
        ]

    @pytest.mark.asyncio
    async def test_trace_captures_metadata(self, store: L4ProceduralMemoryStore):
        event = _make_action_event(
            "weather_api",
            success=False,
            metadata={
                "input": '{"city": "Beijing"}',
                "error": "HTTP 429 Too Many Requests",
                "duration_ms": 150.0,
            },
            task_id="realtime_query",
        )
        skill_id = await store.record_memory_event(event)
        traces = await store.get_recent_traces(skill_id)
        assert len(traces) == 1
        t = traces[0]
        assert t["success"] is False
        assert t["duration_ms"] == 150.0
        assert "429" in (t["error_summary"] or "")
        assert "Beijing" in (t["input_summary"] or "")
        assert t["task_context"] == "realtime_query"

    @pytest.mark.asyncio
    async def test_trace_uses_only_projected_fields(self, store):
        event = _make_action_event(
            task_id="accepted",
            metadata={
                "input": 0, "output": False, "params": "other",
                "result": "other", "task_category": "unrelated",
            },
        )
        skill_id = await store.record_memory_event(event)
        trace, = await store.get_recent_traces(skill_id)
        assert (trace["input_summary"], trace["output_summary"], trace["task_context"]) == (
            "0", "False", "accepted",
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("event_type", [EventTypes.TASK_COMPLETED, EventTypes.TASK_FAILED])
    @pytest.mark.parametrize("task_id", [None, "  "])
    async def test_unidentified_workflow_never_contributes_to_a_shared_skill(
        self, store, event_type, task_id
    ):
        event = projected_event(
            event_type=event_type, source="worker", author_type="system",
            task_id=task_id, content="completed",
        )
        assert await store.record_memory_event(event) is None


class TestTracePruning:
    @pytest.mark.asyncio
    async def test_pruning_keeps_newest_exact_events_and_other_skill_history(self, store, monkeypatch):
        from magi.memory.l4.traces import store as trace_storage

        monkeypatch.setattr(trace_storage, "MAX_TRACES_PER_SKILL", 5)
        other = _make_action_event("other_tool")
        other_id = await store.record_memory_event(other)
        events = [_make_action_event("heavy_tool") for _ in range(8)]
        for event in events:
            skill_id = await store.record_memory_event(event)
        traces = await store.get_recent_traces(skill_id, limit=20)
        assert [row["event_id"] for row in traces] == [events[i].event_id for i in [7, 6, 5, 4, 3]]
        assert [row["event_id"] for row in await store.get_recent_traces(other_id)] == [other.event_id]
        skill = await store.get_skill(skill_name="heavy_tool", skill_category="tool")
        assert skill["total_attempts"] == 8


class TestClearIncludesTraces:
    @pytest.mark.asyncio
    async def test_clear_deletes_traces(self, store: L4ProceduralMemoryStore):
        await store.record_memory_event(_make_action_event("tool_x"))
        skill = await store.get_skill(skill_name="tool_x", skill_category="tool")

        cleared = await store.clear()
        assert cleared >= 1
        traces = await store.get_recent_traces(skill["skill_id"])
        assert len(traces) == 0


class TestTurnIdStorage:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("turn_id", ["turn-abc-123", None], ids=["supplied", "absent"])
    async def test_recent_trace_preserves_exact_event_to_turn_mapping(self, store, turn_id):
        event = _make_action_event("tid_tool", turn_id=turn_id)
        skill_id = await store.record_memory_event(event)
        traces = await store.get_recent_traces(skill_id)
        assert [(row["event_id"], row["turn_id"]) for row in traces] == [(event.event_id, turn_id)]


# ---------------------------------------------------------------------------
# Duration baseline
# ---------------------------------------------------------------------------

class TestDurationBaseline:

    @pytest.mark.asyncio
    async def test_duration_baseline_uses_exact_units_and_retained_trace_percentile(self, store):
        async def times(tool: str) -> tuple[float, float]:
            skill = await store.get_skill(skill_name=tool, skill_category="tool")
            return skill["avg_execution_time_ms"], skill["p95_execution_time_ms"]

        for duration in [*range(1, 20), 1000]:
            await store.record_memory_event(_make_action_event("dur_tool", metadata={"duration_ms": duration}))
        await store.record_memory_event(_make_action_event("other_tool", metadata={"duration_ms": 5000}))
        assert await times("dur_tool") == (59.5, 19.0)
        assert await times("other_tool") == (5000.0, 5000.0)
        for _ in range(50):
            await store.record_memory_event(_make_action_event("dur_tool", metadata={"duration_ms": 5}))
        assert await times("dur_tool") == (pytest.approx(144.0 / 7), 5.0)
        assert await times("other_tool") == (5000.0, 5000.0)
