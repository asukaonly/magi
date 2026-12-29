"""Fold run events by identity before grouping nodes for the chat trace."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from magi.runtime_trace.run_events import AgentRunEvent, AgentRunEventType as Event

from .models import ExecutionTraceNode
from .utils import derive_children_status, safe_int

_CHILD_EVENTS = {Event.CHILD_STARTED, Event.CHILD_CANCELLED, Event.CHILD_COMPLETED}
_CHILD_TERMINALS = {"completed", "partial", "failed", "cancelled", "uncertain", "blocked"}


def project_step_nodes(
    events: list[AgentRunEvent], *, terminal: AgentRunEvent | None, status: str,
) -> list[ExecutionTraceNode]:
    """A poll can settle a previous step. Step boundaries never end a worker or repair."""
    rows: dict[int | None, list[ExecutionTraceNode]] = defaultdict(list)
    started: dict[int, float] = {}
    ended: dict[int, float] = {}
    workers: dict[str, ExecutionTraceNode] = {}
    tools: dict[tuple[int | None, str], ExecutionTraceNode] = {}
    repair: ExecutionTraceNode | None = None

    for event in events:
        index = event.step_index
        if index is not None:
            started.setdefault(index, event.created_at_ms / 1000)
            ended[index] = event.created_at_ms / 1000
        nodes = rows[index]
        kind = event.event_type
        payload = event.payload
        if kind is Event.MODEL_OUTPUT:
            nodes.append(_model_decision(event))
        elif kind is Event.TOOL_CALL_REQUESTED:
            for ordinal, raw in enumerate(payload.get("tool_calls") or []):
                if not isinstance(raw, dict):
                    continue
                identity = f"tool:{event.event_id}:{ordinal}"
                call_id = str(raw.get("id") or identity)
                tool = _node(
                    event, node_id=identity, kind="tool", label=str(raw.get("name") or "Tool call"),
                    status="running", metadata={"tool_call_id": call_id, "tool_name": raw.get("name")},
                )
                tools[index, call_id] = tool
                nodes.append(tool)
        elif kind is Event.TOOL_EFFECT_ADMITTED:
            admitted = tools.get((index, str(payload.get("tool_call_id") or "")))
            if admitted:
                admitted.metadata["effect_class"] = payload.get("effect_class")
        elif kind is Event.TOOL_RESULT:
            _observe_tool(event, nodes, tools)
        elif kind in _CHILD_EVENTS:
            _observe_child(event, nodes, workers)
        elif kind is Event.VALIDATION_COMPLETED:
            nodes.append(_node(
                event, kind="validation", label="Validation",
                status="completed" if payload.get("success") is True else "failed", metadata=payload,
            ))
        elif kind is Event.REPAIR_STARTED:
            repair = _node(
                event, kind="repair", label="Repairing completion requirements", status="running", metadata=payload,
            )
            nodes.append(repair)
        elif kind in {Event.REPAIR_EXHAUSTED, Event.COMPLETION_REJECTED}:
            exhausted = kind is Event.REPAIR_EXHAUSTED
            error = str(payload.get("reason_code") or ("repair_exhausted" if exhausted else "")) or None
            if repair is not None:
                _finish(repair, event, "failed")
                repair.error = error
                repair = None
            nodes.append(_node(
                event, kind="repair" if exhausted else "validation",
                label="Repair budget exhausted" if exhausted else "Completion check",
                status="failed", error=error, metadata=payload,
            ))
        elif kind is Event.REASONING_DEPTH_CHANGED:
            nodes.append(_node(
                event, kind="reasoning", label="Reasoning depth adjusted", status="completed", metadata=payload,
            ))

    if terminal is not None:
        if repair is not None:
            _finish(repair, terminal, status)
        for tool in tools.values():
            # A requested call has no receipt. A finished run cannot prove it succeeded.
            outcome = status if status in {"cancelled", "suspended", "blocked"} else "uncertain"
            if "effect_class" in tool.metadata and tool.metadata["effect_class"] != "read_only":
                outcome = "uncertain"
            _finish(tool, terminal, outcome)
        for worker in workers.values():
            if worker.ended_at is None and worker.metadata.get("ownership") == "parent":
                # Only a child receipt can establish the result of its operation.
                _finish(worker, terminal, "suspended" if status == "suspended" else "uncertain")

    result = rows.pop(None, [])
    for step in sorted(started):
        children = rows[step]
        if not children:
            continue
        outcome = derive_children_status(children)
        last_at = max(child.ended_at or 0.0 for child in children)
        result.append(ExecutionTraceNode(
            id=f"step:{step}", kind="attempt", label=f"Step {step}", status=outcome,
            started_at=started[step], ended_at=None if outcome == "running" else max(ended[step], last_at),
            metadata={"step_index": step}, children=children,
        ))
    return result


def _finish(node: ExecutionTraceNode, event: AgentRunEvent, status: str) -> None:
    node.status = status
    node.ended_at = event.created_at_ms / 1000


def _observe_child(
    event: AgentRunEvent, nodes: list[ExecutionTraceNode], workers: dict[str, ExecutionTraceNode],
) -> None:
    payload = event.payload
    identity = str(payload.get("child_run_id") or event.event_id)
    worker = workers.get(identity)
    if worker is None:
        worker = _node(
            event, node_id=f"child:{identity}", kind="worker", label=str(payload.get("preset") or "Child run"),
            status="running", metadata=payload,
        )
        workers[identity] = worker
        nodes.append(worker)
    if worker.ended_at is not None:
        return
    worker.metadata.update(payload)
    if event.event_type is Event.CHILD_CANCELLED:
        _finish(worker, event, "cancelled")
    elif event.event_type is Event.CHILD_COMPLETED:
        reported = str(payload.get("status") or "")
        _finish(worker, event, reported if reported in _CHILD_TERMINALS else "uncertain")
    elif payload.get("status") == "suspended_waiting_user":
        worker.status = "suspended"


def _observe_tool(
    event: AgentRunEvent, nodes: list[ExecutionTraceNode],
    tools: dict[tuple[int | None, str], ExecutionTraceNode],
) -> None:
    payload = event.payload
    raw = payload.get("metadata")
    metadata = raw if isinstance(raw, dict) else {}
    call_id = str(metadata.get("tool_call_id") or "").strip()
    tool = tools.pop((event.step_index, call_id), None)
    if tool is None:
        tool = _node(
            event, kind="tool", label=str(payload.get("source") or "Tool call"),
            status="running", metadata={"tool_call_id": call_id or None},
        )
        nodes.append(tool)
    span_id = payload.get("span_id")
    if isinstance(span_id, str) and span_id:
        tool.source_span_id = span_id
    effect = payload.get("effect_state")
    success = payload.get("status") == "succeeded"
    tool.error = str(metadata.get("error_code") or "").strip() or None
    if effect in ("uncertain", "attempting") or tool.error == "TOOL_EFFECT_UNCERTAIN":
        outcome = "uncertain"
    elif not success and effect == "succeeded":
        outcome = "partial"
    elif tool.error == "CANCELLED":
        outcome = "cancelled"
    else:
        outcome = "completed" if success else "failed"
    _finish(tool, event, outcome)
    tool.metadata.update(
        effect_class=metadata.get("effect_class"), effect_state=effect,
        replay_policy=metadata.get("replay_policy"), evidence_id=payload.get("evidence_id"),
    )


def _model_decision(event: AgentRunEvent) -> ExecutionTraceNode:
    payload = event.payload
    raw_trace = payload.get("llm_trace")
    trace = raw_trace if isinstance(raw_trace, dict) else {}
    duration_ms = safe_int(trace.get("duration_ms"))
    node = _node(
        event,
        kind="llm",
        label="Model decision",
        status="completed",
        metadata={
            "model": trace.get("model"),
            "provider": trace.get("provider"),
            "tool_call_count": safe_int(payload.get("tool_call_count")),
            "usage_available": trace.get("usage_available"),
            "duration_ms": duration_ms,
            "input_tokens": safe_int(trace.get("input_tokens")),
            "output_tokens": safe_int(trace.get("output_tokens")),
            "reasoning_tokens": safe_int(trace.get("reasoning_tokens")),
            "cache_read_tokens": safe_int(trace.get("cache_read_tokens")),
            "cache_write_tokens": safe_int(trace.get("cache_write_tokens")),
            "thinking_enabled": trace.get("thinking_enabled"),
            "thinking_depth": trace.get("thinking_depth"),
        },
    )
    span_id = trace.get("span_id")
    if isinstance(span_id, str) and span_id:
        node.source_span_id = span_id
    if duration_ms > 0 and node.ended_at is not None:
        node.started_at = max(0.0, node.ended_at - duration_ms / 1000)
    return node


def _node(
    event: AgentRunEvent,
    *,
    kind: str,
    label: str,
    status: str,
    node_id: str | None = None,
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ExecutionTraceNode:
    terminal = status not in {"running", "pending"}
    return ExecutionTraceNode(
        id=node_id or event.event_id,
        kind=kind,
        label=label,
        status=status,
        started_at=event.created_at_ms / 1000,
        ended_at=(event.created_at_ms / 1000 if terminal else None),
        error=error,
        metadata=dict(metadata or {}),
    )
