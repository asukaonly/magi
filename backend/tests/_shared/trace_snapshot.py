"""Scoped chat traces for tests outside the trace store."""

from magi.runtime_trace.chat_trace.models import ExecutionTraceSnapshot
from magi.runtime_trace.chat_trace.run_event_projection import project_run_events
from magi.runtime_trace.run_events import AgentRunEvent, AgentRunEventType


def completed_trace(*, user_id: str, session_id: str, turn_id: str) -> ExecutionTraceSnapshot:
    """Use the production projection for an isolated completed turn."""
    event = AgentRunEvent(
        event_id="completed", run_id="run", sequence=1, event_type=AgentRunEventType.RUN_COMPLETED,
        created_at_ms=1000, user_id=user_id, session_id=session_id, turn_id=turn_id,
        payload={"delivery_status": "completed"},
    )
    snapshot = project_run_events([event], user_id=user_id, session_id=session_id, turn_id=turn_id)
    assert snapshot is not None
    return snapshot
