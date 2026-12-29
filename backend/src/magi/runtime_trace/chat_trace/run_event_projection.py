"""Project canonical agent-run events into chat execution read models."""

from __future__ import annotations

from typing import Any, Iterable

from magi.core.chat_read_models import assistant_delivery_state
from magi.runtime_trace.run_events import AgentRunEvent, AgentRunEventType

from .step_projection import project_step_nodes
from .utils import count_step_statuses, safe_int
from .models import (
    ExecutionPlanStepSummary,
    ExecutionPlanSummary,
    ExecutionTraceNode,
    ExecutionTraceSnapshot,
    ExecutionTraceSummary,
)

_TERMINAL_EVENT_STATUS = {
    AgentRunEventType.RUN_COMPLETED: "completed",
    AgentRunEventType.RUN_FAILED: "failed",
    AgentRunEventType.RUN_CANCELLED: "cancelled",
    AgentRunEventType.RUN_SUSPENDED: "suspended",
    AgentRunEventType.RUN_BLOCKED: "blocked",
}


def project_run_events(
    events: Iterable[AgentRunEvent | dict[str, Any]],
    *,
    user_id: str,
    session_id: str,
    turn_id: str,
    run_plan: dict[str, Any] | None = None,
) -> ExecutionTraceSnapshot | None:
    """Build all user-facing run state from one ordered event stream."""

    ordered = sorted((_coerce_event(item) for item in events), key=lambda item: item.sequence)
    if not ordered:
        return None
    run_id = ordered[0].run_id
    started_at_ms = ordered[0].created_at_ms
    terminal_event = None
    for event in ordered:
        if event.event_type in _TERMINAL_EVENT_STATUS:
            terminal_event = event
        elif event.event_type in {AgentRunEventType.RUN_STARTED, AgentRunEventType.RUN_RESUMED}:
            terminal_event = None
    status = _TERMINAL_EVENT_STATUS[terminal_event.event_type] if terminal_event is not None else "running"
    if terminal_event is not None:
        status = assistant_delivery_state(
            status, terminal_event.payload.get("delivery_status"), terminal_event.payload.get("failure_reason"),
        )
    ended_at_ms = terminal_event.created_at_ms if terminal_event is not None else None
    step_nodes = project_step_nodes(ordered, terminal=terminal_event, status=status)
    plan_summary = _project_plan_summary(run_plan)
    metrics = _project_metrics(ordered, started_at_ms=started_at_ms, ended_at_ms=ended_at_ms)
    root = ExecutionTraceNode(
        id=f"run:{run_id}",
        kind="root",
        label="Agent run",
        status=status,
        started_at=started_at_ms / 1000,
        ended_at=(ended_at_ms / 1000 if ended_at_ms is not None else None),
        error=(
            str(terminal_event.payload.get("failure_reason") or "").strip() or None
            if status in {"failed", "blocked", "uncertain", "partial"} and terminal_event is not None
            else None
        ),
        metadata={
            "run_id": run_id,
            "canonical_run_events": True,
            "event_count": len(ordered),
        },
        children=step_nodes,
    )
    active_steps, completed_steps, failed_steps = _count_steps(step_nodes)
    summary = ExecutionTraceSummary(
        turn_id=turn_id,
        mode="agent_loop",
        status=status,
        headline=_headline(status=status, events=ordered),
        active_steps=active_steps,
        completed_steps=completed_steps,
        failed_steps=failed_steps,
        duration_seconds=round(
            max(0, (ended_at_ms or ordered[-1].created_at_ms) - started_at_ms) / 1000,
            3,
        ),
        trace_available=bool(step_nodes),
        plan_summary=plan_summary,
        total_input_tokens=int(metrics["input_tokens"]),
        total_output_tokens=int(metrics["output_tokens"]),
        total_reasoning_tokens=int(metrics["reasoning_tokens"]),
        runtime_metrics=metrics,
    )
    return ExecutionTraceSnapshot(
        turn_id=turn_id,
        user_id=user_id,
        session_id=session_id,
        status=status,
        mode="agent_loop",
        started_at=started_at_ms / 1000,
        ended_at=(ended_at_ms / 1000 if ended_at_ms is not None else None),
        continued_from_turn_id=None,
        continued_from_trace_id=None,
        superseded_by_turn_id=None,
        supersession_reason=None,
        summary=summary,
        root=root,
        task_root_turn_id=_chat_root(ordered, user_id=user_id, session_id=session_id, turn_id=turn_id),
    )


def _chat_root(
    events: list[AgentRunEvent], *, user_id: str, session_id: str, turn_id: str,
) -> str | None:
    """Require all admissions of this journal to name the same owner and durable chat root."""
    root: str | None = None
    for event in events:
        if event.event_type not in {AgentRunEventType.RUN_STARTED, AgentRunEventType.RUN_RESUMED}:
            continue
        if (event.user_id, event.session_id, event.turn_id) != (user_id, session_id, turn_id):
            return None
        key = event.payload.get("root_id")
        if event.payload.get("root_kind") != "chat" or not isinstance(key, str) or not key.strip():
            return None
        if root is not None and root != key:
            return None
        root = key
    return root


def _project_plan_summary(plan: dict[str, Any] | None) -> ExecutionPlanSummary | None:
    if not isinstance(plan, dict):
        return None
    raw_items = plan.get("items")
    if not isinstance(raw_items, list):
        return None
    steps = [
        ExecutionPlanStepSummary(
            subtask_id=str(item.get("id") or "").strip() or None,
            label=str(item.get("content") or item.get("title") or "").strip(),
            status=str(item.get("status") or "pending"),
        )
        for item in raw_items
        if isinstance(item, dict) and str(item.get("content") or item.get("title") or "").strip()
    ]
    if not steps:
        return None
    terminal = sum(
        step.status in {"completed", "blocked", "skipped", "cancelled"} for step in steps
    )
    return ExecutionPlanSummary(
        planner="main_model",
        parallel_mode="sequential",
        total_steps=len(steps),
        remaining_steps=max(0, len(steps) - terminal),
        steps=steps,
    )


def _project_metrics(
    events: list[AgentRunEvent],
    *,
    started_at_ms: int,
    ended_at_ms: int | None,
) -> dict[str, Any]:
    event_types = [event.event_type for event in events]
    attempts = [event for event in events if event.event_type is AgentRunEventType.MODEL_ATTEMPT]
    tool_results = [event for event in events if event.event_type is AgentRunEventType.TOOL_RESULT]
    validations = [
        event for event in events if event.event_type is AgentRunEventType.VALIDATION_COMPLETED
    ]
    first_action = next(
        (
            event
            for event in events
            if event.event_type
            in {
                AgentRunEventType.MODEL_OUTPUT,
                AgentRunEventType.TOOL_CALL_REQUESTED,
                AgentRunEventType.CHILD_STARTED,
                AgentRunEventType.COMPLETION_REQUESTED,
            }
        ),
        None,
    )
    input_tokens = output_tokens = reasoning_tokens = 0
    for event in attempts:
        trace = event.payload
        if not trace.get("usage_available"):
            continue
        input_tokens += safe_int(trace.get("input_tokens"))
        output_tokens += safe_int(trace.get("output_tokens"))
        reasoning_tokens += safe_int(trace.get("reasoning_tokens"))
    return {
        "runtime_latency_ms": max(
            0,
            int((ended_at_ms or events[-1].created_at_ms) - started_at_ms),
        ),
        "first_action_latency_ms": (
            max(0, first_action.created_at_ms - started_at_ms) if first_action is not None else None
        ),
        "model_calls": len(attempts),
        "model_calls_without_usage": sum(not event.payload.get("usage_available") for event in attempts),
        "tool_calls": sum(
            len(event.payload.get("tool_calls") or [])
            for event in events
            if event.event_type is AgentRunEventType.TOOL_CALL_REQUESTED
        ),
        "tool_failures": sum(event.payload.get("status") != "succeeded" for event in tool_results),
        "tool_recovery_expansions": event_types.count(AgentRunEventType.CAPABILITIES_EXPANDED),
        "validation_attempts": len(validations),
        "validation_failures": sum(not bool(event.payload.get("success")) for event in validations),
        "repair_iterations": event_types.count(AgentRunEventType.REPAIR_STARTED),
        "repair_exhaustions": event_types.count(AgentRunEventType.REPAIR_EXHAUSTED),
        "reasoning_escalations": event_types.count(AgentRunEventType.REASONING_DEPTH_CHANGED),
        "child_fanout": _child_count(events, AgentRunEventType.CHILD_STARTED),
        "child_cancellations": _child_count(events, AgentRunEventType.CHILD_CANCELLED),
        "completion_gate_checks": event_types.count(AgentRunEventType.COMPLETION_REQUESTED),
        "completion_gate_rejections": event_types.count(AgentRunEventType.COMPLETION_REJECTED),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
    }


def _headline(*, status: str, events: list[AgentRunEvent]) -> str:
    if status == "completed":
        return "Run completed"
    if status == "partial":
        return "Partially completed"
    if status == "uncertain":
        return "Outcome unconfirmed"
    if status == "failed":
        return "Run failed"
    if status == "cancelled":
        return "Run cancelled"
    if status == "suspended":
        return "Run suspended"
    if status == "blocked":
        return "Run blocked"
    if any(event.event_type is AgentRunEventType.REPAIR_STARTED for event in events):
        return "Repairing and validating"
    if any(event.event_type is AgentRunEventType.CHILD_STARTED for event in events):
        return "Running child tasks"
    if any(event.event_type is AgentRunEventType.TOOL_CALL_REQUESTED for event in events):
        return "Running tools"
    return "Thinking"


def _count_steps(nodes: list[ExecutionTraceNode]) -> tuple[int, int, int]:
    semantic = [
        node
        for node in _walk(nodes)
        if node.kind in {"attempt", "tool", "worker", "validation", "repair"}
    ]
    return count_step_statuses(node.status for node in semantic)


def _child_count(events: list[AgentRunEvent], kind: AgentRunEventType) -> int:
    return len({
        str(event.payload.get("child_run_id") or event.event_id)
        for event in events if event.event_type is kind
    })


def _walk(nodes: list[ExecutionTraceNode]) -> list[ExecutionTraceNode]:
    output: list[ExecutionTraceNode] = []
    for node in nodes:
        output.append(node)
        output.extend(_walk(node.children))
    return output


def _coerce_event(value: AgentRunEvent | dict[str, Any]) -> AgentRunEvent:
    return value if isinstance(value, AgentRunEvent) else AgentRunEvent.from_dict(value)


__all__ = ["project_run_events"]
