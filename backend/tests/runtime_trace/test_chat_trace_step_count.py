"""Tests for semantic execution-step summary counts."""

import pytest

from magi.runtime_trace.chat_trace.models import ExecutionTraceNode
from magi.runtime_trace.chat_trace.snapshot_builder import build_snapshot_from_trace_rows
from magi.runtime_trace.chat_trace.summary import count_steps


def _node(
    node_id: str,
    kind: str,
    status: str = "completed",
    *,
    children: list[ExecutionTraceNode] | None = None,
    tool_call_id: str | None = None,
) -> ExecutionTraceNode:
    return ExecutionTraceNode(
        id=node_id,
        kind=kind,
        label=node_id,
        status=status,
        metadata={"tool_call_id": tool_call_id} if tool_call_id else {},
        children=children or [],
    )


def test_count_steps_uses_semantic_actions_only() -> None:
    tool_invocation = _node(
        "invoke-1",
        "tool_invocation",
        tool_call_id="call-1",
    )
    root = _node(
        "root",
        "root",
        children=[
            _node("intent", "intent"),
            _node("llm", "llm"),
            _node(
                "tool-1",
                "tool",
                children=[tool_invocation],
                tool_call_id="call-1",
            ),
            _node("attempt-1", "attempt", "failed"),
            _node("skill-1", "skill", "running"),
            _node("response", "response"),
        ],
    )

    assert count_steps(root) == (1, 1, 1)


def test_count_steps_deduplicates_semantic_tool_call_rows() -> None:
    root = _node(
        "root",
        "root",
        children=[
            _node("tool-1", "tool", tool_call_id="call-1"),
            _node("tool-1", "tool", tool_call_id="call-1"),
        ],
    )

    assert count_steps(root) == (0, 1, 0)


def test_incomplete_tool_or_worker_does_not_increment_completed_counts() -> None:
    root = _node("root", "root", children=[
        _node("receipt", "tool", "completed", tool_call_id="call"),
        _node("receipt", "tool", "uncertain", tool_call_id="call"),
        _node("receipt", "tool", "completed", tool_call_id="call"),
        _node("a", "worker", "partial"),
        _node("b", "worker", "cancelled"),
        _node("c", "worker", "blocked"),
    ])
    assert count_steps(root) == (0, 0, 0)


def _recorded_turn(status: str, *, start: int | None = 1000, mode: str | None = "agent_run"):
    prefix = "x" * 200
    return build_snapshot_from_trace_rows(
        user_id="user", session_id="session",
        turn={
            "turn_id": "turn", "status": status, "mode": mode,
            "started_at_ms": start, "ended_at_ms": 2200,
        },
        spans=[
            {
                "span_id": "a", "node_type": "tool_call", "status": "completed",
                "result_preview": prefix + "a", "started_at_ms": 1320,
            },
            {
                "span_id": "b", "node_type": "response_emit", "status": "completed",
                "result_preview": prefix + "b", "started_at_ms": 2120,
            },
        ],
        llm_calls=[], tool_calls=[],
    )


def test_committed_reply_is_not_a_duplicate_of_a_tool_with_the_same_prefix() -> None:
    snapshot = _recorded_turn("completed")
    assert snapshot
    assert [(node.kind, node.result_preview[-1]) for node in snapshot.root.children] == [
        ("tool", "a"), ("response", "b"),
    ]


@pytest.mark.parametrize(("status", "headline"), [
    ("partial", "Partially completed"),
    ("uncertain", "Outcome unconfirmed"),
    ("blocked", "Run blocked"),
    ("cancelled", "Run cancelled"),
    ("interrupted", "Run interrupted"),
    ("merged", "Input merged"),
    ("suspended", "Run suspended"),
    ("failed", "Run failed"),
    ("completed", "Run completed"),
])
def test_recorded_turn_headline_describes_the_turn_outcome(status: str, headline: str) -> None:
    snapshot = _recorded_turn(status)
    assert snapshot and snapshot.summary.status == snapshot.root.status == snapshot.to_dict()["status"] == status
    assert snapshot.summary.headline == headline
    if status == "cancelled":
        assert [node.kind for node in snapshot.root.children] == ["tool"]


@pytest.mark.parametrize("status", ["success", "done", "ok", "unrecognized"])
def test_unrecognized_turn_status_cannot_assert_success_or_activity(status: str) -> None:
    snapshot = _recorded_turn(status, mode=None)
    assert snapshot and snapshot.summary.status == snapshot.to_dict()["status"] == snapshot.root.status == "unknown"
    assert snapshot.summary.mode == snapshot.to_dict()["mode"] == "unknown"
    assert snapshot.summary.headline == "Status unknown"


@pytest.mark.parametrize(("status", "start"), [("running", 1000), ("completed", None)])
def test_elapsed_time_requires_a_recorded_start_and_a_closed_turn(status: str, start: int | None) -> None:
    snapshot = _recorded_turn(status, start=start)
    assert snapshot and snapshot.summary.duration_seconds == 0.0


def test_reused_provider_call_id_in_two_steps_cannot_erase_a_completed_action() -> None:
    first = _node("first", "tool", tool_call_id="call")
    second = _node("second", "tool", "failed", tool_call_id="call")
    first.metadata["parent_span_id"] = "step-a"
    second.metadata["parent_span_id"] = "step-b"
    root = _node("root", "root", children=[first, second])
    assert count_steps(root) == (0, 1, 1)
