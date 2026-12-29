"""Project a chat turn that has trace spans but no run journal."""

from __future__ import annotations

from typing import Any

from .models import ExecutionTraceSnapshot, ExecutionTraceSummary
from .summary import count_steps, status_headline
from .tree import build_runtime_trace_root
from .utils import optional_text, safe_int


def build_snapshot_from_trace_rows(
    *,
    user_id: str,
    session_id: str,
    turn: dict[str, Any],
    spans: list[dict[str, Any]],
    llm_calls: list[dict[str, Any]],
    tool_calls: list[dict[str, Any]],
) -> ExecutionTraceSnapshot | None:
    """Keep the recorded outcome, execution mode and timing independent of child activity."""
    turn_id = optional_text(turn.get("turn_id"))
    if turn_id is None:
        return None
    root = build_runtime_trace_root(turn=turn, spans=spans, llm_calls=llm_calls, tool_calls=tool_calls)
    active, completed, failed = count_steps(root)
    elapsed = 0.0
    if root.started_at is not None and root.ended_at is not None:
        elapsed = round(max(0.0, root.ended_at - root.started_at), 3)

    def tokens(field: str) -> int:
        return sum(safe_int(call.get(field)) for call in llm_calls)

    summary = ExecutionTraceSummary(
        turn_id=turn_id,
        mode=optional_text(turn.get("mode")) or "unknown",
        status=root.status,
        headline=status_headline(
            root.status, activity="Running tool chain" if active or completed else "Thinking",
        ),
        active_steps=active,
        completed_steps=completed,
        failed_steps=failed,
        duration_seconds=elapsed,
        trace_available=bool(root.children),
        continued_from_turn_id=optional_text(turn.get("continued_from_turn_id")),
        continued_from_trace_id=optional_text(turn.get("continued_from_trace_id")),
        superseded_by_turn_id=optional_text(turn.get("superseded_by_turn_id")),
        supersession_reason=optional_text(turn.get("supersession_reason")),
        total_input_tokens=tokens("input_tokens"),
        total_output_tokens=tokens("output_tokens"),
        total_reasoning_tokens=tokens("reasoning_tokens"),
    )
    return ExecutionTraceSnapshot(
        turn_id=turn_id, user_id=user_id, session_id=session_id, summary=summary, root=root,
    )
