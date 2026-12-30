"""Memory domains and retention are assigned at projection."""

from __future__ import annotations

from _shared.memory_events import projected_event
from magi.events.events import EventTypes
from magi.memory.event_contracts import IngestTarget, MemoryDomain, MemoryEvent, RetentionClass


def test_chat_evidence_is_persistent():
    event = projected_event(
        event_type=EventTypes.USER_MESSAGE, source="chat", author_type="user",
        content="hello", user_id="u1", correlation_id="corr-1",
    )
    assert isinstance(event, MemoryEvent)
    assert event.memory_domain == MemoryDomain.USER_AUTHORED
    assert event.ingest_target == IngestTarget.L1_ONLY
    assert event.retention_class == RetentionClass.PERMANENT


def test_task_completion_cannot_teach_user_facts():
    event = projected_event(
        event_type=EventTypes.TASK_COMPLETED, source="runtime", author_type="system",
        content="done", task_id="task-1", correlation_id="corr-3",
    )
    assert event.ingest_target == IngestTarget.L1_ONLY
    assert event.memory_domain == MemoryDomain.RUNTIME_TELEMETRY
    assert event.cognition_eligible is False
    assert event.retention_class == RetentionClass.COMPRESSIBLE


def test_trace_runtime_event_preserves_explicit_scope():
    event = projected_event(
        event_type="TRACE_NODE_COMPLETED", source="tracing", author_type="system",
        content="completed", user_id="u1", session_id="s1", turn_id="turn-1",
    )
    assert event.ingest_target == IngestTarget.RUNTIME_ONLY
    assert event.memory_domain == MemoryDomain.RUNTIME_TELEMETRY
    assert (event.user_id, event.session_id, event.turn_id) == ("u1", "s1", "turn-1")


def test_action_executed_event_is_disposable_telemetry():
    event = projected_event(
        event_type=EventTypes.ACTION_EXECUTED, source="tracing", author_type="tool",
        content="browser.open", source_item_id="browser.open", content_type="tool_result",
    )
    assert event.ingest_target == IngestTarget.RUNTIME_ONLY
    assert event.memory_domain == MemoryDomain.RUNTIME_TELEMETRY
    assert event.cognition_eligible is False
    assert event.retention_class == RetentionClass.DISPOSABLE
