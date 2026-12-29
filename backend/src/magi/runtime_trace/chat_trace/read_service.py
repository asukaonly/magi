"""Read-side aggregation service for per-turn execution traces."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from ..context_sent import get_context_sent_store
from .detail_enrichment import enrich_projected_trace
from .models import ExecutionTraceSnapshot
from .runtime_rows import TraceRows, read_trace_rows
from .run_event_projection import project_run_events
from .snapshot_builder import build_snapshot_from_trace_rows


class ChatTraceReadService:
    """Read chat traces without exposing the model input to tools or history."""

    def __init__(self, *, db_path: Path) -> None:
        self._db_path = db_path

    def get_read_revision(self, *, user_id: str, session_id: str) -> str:
        """Read the durable owner revision without projecting trace event trees."""
        with read_trace_rows(self._db_path, user_id=user_id, session_id=session_id) as rows:
            return rows.revision() if rows is not None else "empty:0"

    def get_trace_snapshot(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> ExecutionTraceSnapshot | None:
        snapshot = self._execution_detail(user_id=user_id, session_id=session_id, turn_id=turn_id)
        if snapshot is not None and (ref := snapshot.last_model_input()) is not None:
            snapshot.context_sent = get_context_sent_store().get(ref)
        return snapshot

    async def aget_execution_detail(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> dict[str, Any] | None:
        """Read one execution tree without loading the private model input."""
        detail = await asyncio.to_thread(
            self._execution_detail, user_id=user_id, session_id=session_id, turn_id=turn_id,
        )
        return detail.to_dict() if detail is not None else None

    async def latest_turn_id(
        self, *, user_id: str, session_id: str, before_turn_id: str | None,
    ) -> str | None:
        """Select one scoped turn by start time without projecting session history."""
        def latest() -> str | None:
            with read_trace_rows(self._db_path, user_id=user_id, session_id=session_id) as rows:
                return rows.latest_turn_id(before_turn_id) if rows is not None else None

        return await asyncio.to_thread(latest)

    def _execution_detail(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> ExecutionTraceSnapshot | None:
        if not turn_id.strip():
            return None
        with read_trace_rows(self._db_path, user_id=user_id, session_id=session_id) as rows:
            return _project(rows, turn_id.strip()) if rows is not None else None

    def get_trace_summary(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> dict[str, Any] | None:
        snapshot = self._execution_detail(user_id=user_id, session_id=session_id, turn_id=turn_id)
        return snapshot.summary.to_dict() if snapshot is not None else None

    async def aget_trace_snapshot(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> ExecutionTraceSnapshot | None:
        return await asyncio.to_thread(
            self.get_trace_snapshot, user_id=user_id, session_id=session_id, turn_id=turn_id,
        )

    async def aget_trace_summary(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> dict[str, Any] | None:
        return await asyncio.to_thread(
            self.get_trace_summary, user_id=user_id, session_id=session_id, turn_id=turn_id,
        )

    def get_turn_activity_map(self, *, user_id: str, session_id: str) -> dict[str, dict[str, Any]]:
        with read_trace_rows(self._db_path, user_id=user_id, session_id=session_id) as rows:
            if rows is None:
                return {}
            return {
                turn_id: snapshot.summary.to_dict()
                for turn_id in rows.turn_ids()
                if (snapshot := _project(rows, turn_id)) is not None
            }


def _project(rows: TraceRows, turn_id: str) -> ExecutionTraceSnapshot | None:
    turn = rows.turn(turn_id)
    events, plan = rows.journal(turn_id=turn_id, run_id=turn["run_id"] if turn else None)
    projection = project_run_events(
        events, user_id=rows.user_id, session_id=rows.session_id, turn_id=turn_id, run_plan=plan,
    )
    if turn is None or (events and projection is None):
        return projection
    trace_id = str(turn["trace_id"])
    spans, llm_calls, tool_calls = rows.details(turn_id=turn_id, trace_id=trace_id)
    if projection is not None:
        enrich_projected_trace(
            projection, trace_id=trace_id, spans=spans, llm_calls=llm_calls, tool_calls=tool_calls,
        )
        return projection
    return build_snapshot_from_trace_rows(
        user_id=rows.user_id, session_id=rows.session_id,
        turn=turn, spans=spans, llm_calls=llm_calls, tool_calls=tool_calls,
    )
