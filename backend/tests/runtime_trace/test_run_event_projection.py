from __future__ import annotations

import json
import sqlite3

from _shared.db_schema import apply_chain_schema

from magi.runtime_trace.run_events import AgentRunEvent, AgentRunEventType
from magi.runtime_trace.chat_trace.detail_enrichment import enrich_projected_trace
from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService
from magi.runtime_trace.chat_trace.run_event_projection import project_run_events


def _event(
    sequence: int,
    event_type: AgentRunEventType,
    *,
    step_index: int | None = None,
    payload: dict | None = None,
) -> AgentRunEvent:
    return AgentRunEvent(
        event_id=f"event-{sequence}",
        run_id="run-1",
        sequence=sequence,
        event_type=event_type,
        created_at_ms=1_000 + sequence * 100,
        turn_id="turn-1",
        session_id="session-1",
        user_id="user-1",
        step_index=step_index,
        payload=dict(payload or {}),
    )


def test_projection_builds_plan_worker_validation_repair_and_metrics() -> None:
    events = [
        _event(1, AgentRunEventType.RUN_STARTED),
        _event(2, AgentRunEventType.STEP_STARTED, step_index=1),
        _event(
            3, AgentRunEventType.MODEL_ATTEMPT, step_index=1,
            payload={"usage_available": True, "input_tokens": 10, "output_tokens": 4, "reasoning_tokens": 2},
        ),
        _event(
            3,
            AgentRunEventType.MODEL_OUTPUT,
            step_index=1,
            payload={
                "llm_trace": {
                    "input_tokens": 10,
                    "output_tokens": 4,
                    "reasoning_tokens": 2,
                }
            },
        ),
        _event(
            4,
            AgentRunEventType.TOOL_CALL_REQUESTED,
            step_index=1,
            payload={"tool_calls": [{"id": "call-1", "name": "todo_write"}]},
        ),
        _event(
            5,
            AgentRunEventType.TOOL_RESULT,
            step_index=1,
            payload={
                "source": "todo_write",
                "status": "succeeded",
                "metadata": {"tool_call_id": "call-1"},
            },
        ),
        _event(6, AgentRunEventType.PLAN_UPDATED, step_index=1),
        _event(
            7,
            AgentRunEventType.CHILD_STARTED,
            step_index=1,
            payload={"child_run_id": "child-1", "preset": "review"},
        ),
        _event(
            8,
            AgentRunEventType.CHILD_COMPLETED,
            step_index=1,
            payload={"child_run_id": "child-1", "preset": "review", "status": "completed"},
        ),
        _event(
            9,
            AgentRunEventType.VALIDATION_COMPLETED,
            step_index=1,
            payload={"success": False},
        ),
        _event(
            10,
            AgentRunEventType.COMPLETION_REJECTED,
            step_index=1,
            payload={"reason_code": "validation_failed", "repairable": True},
        ),
        _event(
            11,
            AgentRunEventType.REASONING_DEPTH_CHANGED,
            step_index=1,
            payload={"previous_depth": "low", "effective_depth": "medium"},
        ),
        _event(
            12,
            AgentRunEventType.REPAIR_STARTED,
            step_index=1,
            payload={"repair_iteration": 1, "reason_code": "validation_failed"},
        ),
        _event(13, AgentRunEventType.RUN_COMPLETED, step_index=2, payload={"delivery_status": "completed"}),
    ]

    snapshot = project_run_events(
        events,
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
        run_plan={
            "items": [
                {"id": "todo-1", "content": "Inspect", "status": "completed"},
                {"id": "todo-2", "content": "Fix", "status": "in_progress"},
            ]
        },
    )

    assert snapshot is not None
    assert snapshot.summary.status == "completed"
    assert snapshot.summary.plan_summary is not None
    assert [step.label for step in snapshot.summary.plan_summary.steps] == ["Inspect", "Fix"]
    assert snapshot.summary.plan_summary.remaining_steps == 1
    assert snapshot.summary.runtime_metrics == {
        "runtime_latency_ms": 1200,
        "first_action_latency_ms": 200,
        "model_calls": 1,
        "model_calls_without_usage": 0,
        "tool_calls": 1,
        "tool_failures": 0,
        "tool_recovery_expansions": 0,
        "validation_attempts": 1,
        "validation_failures": 1,
        "repair_iterations": 1,
        "repair_exhaustions": 0,
        "reasoning_escalations": 1,
        "child_fanout": 1,
        "child_cancellations": 0,
        "completion_gate_checks": 0,
        "completion_gate_rejections": 1,
        "input_tokens": 10,
        "output_tokens": 4,
        "reasoning_tokens": 2,
    }
    kinds = [child.kind for step in snapshot.root.children for child in step.children]
    assert {"tool", "worker", "validation", "repair", "reasoning"}.issubset(kinds)


def test_projection_marks_running_repair_failed_when_budget_is_exhausted() -> None:
    events = [
        _event(1, AgentRunEventType.RUN_STARTED),
        _event(
            2,
            AgentRunEventType.REPAIR_STARTED,
            step_index=1,
            payload={"repair_iteration": 1, "reason_code": "validation_failed"},
        ),
        _event(
            3,
            AgentRunEventType.REPAIR_EXHAUSTED,
            step_index=2,
            payload={"reason_code": "repair_exhausted", "repair_iterations": 1},
        ),
        _event(
            4,
            AgentRunEventType.RUN_BLOCKED,
            step_index=2,
            payload={"failure_reason": "repair_exhausted"},
        ),
    ]

    snapshot = project_run_events(
        events,
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
    )

    assert snapshot is not None
    repair_nodes = [
        child
        for step in snapshot.root.children
        for child in step.children
        if child.kind == "repair"
    ]
    assert [(node.label, node.status) for node in repair_nodes] == [
        ("Repairing completion requirements", "failed"),
        ("Repair budget exhausted", "failed"),
    ]
    assert snapshot.root.children[0].status == "failed"
    assert snapshot.summary.runtime_metrics["repair_exhaustions"] == 1


def test_chat_trace_read_service_prefers_canonical_run_events(tmp_path) -> None:
    db_path = tmp_path / "runtime_trace.db"
    apply_chain_schema("runtime_trace", db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            INSERT INTO agent_run_manifests (
                run_id, turn_id, session_id, user_id, manifest_json,
                created_at_ms, updated_at_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("run-1", "turn-1", "session-1", "user-1", "{}", 1000, 1000),
        )
        for event in (
            _event(1, AgentRunEventType.RUN_STARTED),
            _event(
                2,
                AgentRunEventType.MODEL_OUTPUT,
                step_index=1,
                payload={
                    "llm_trace": {
                        "span_id": "llm-1",
                        "provider": "openai",
                        "model": "gpt-test",
                        "duration_ms": 450,
                        "input_tokens": 12,
                        "output_tokens": 2,
                        "reasoning_tokens": 1,
                        "thinking_enabled": True,
                        "thinking_depth": "low",
                    }
                },
            ),
            _event(3, AgentRunEventType.RUN_COMPLETED, step_index=1, payload={"delivery_status": "completed"}),
        ):
            connection.execute(
                """
                INSERT INTO agent_run_events (
                    event_id, run_id, sequence, turn_id, session_id, user_id,
                    event_type, step_index, payload_json, created_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.run_id,
                    event.sequence,
                    event.turn_id,
                    event.session_id,
                    event.user_id,
                    event.event_type.value,
                    event.step_index,
                    json.dumps(event.payload),
                    event.created_at_ms,
                ),
            )
        connection.execute(
            """
            INSERT INTO trace_turns (
                trace_id, turn_id, session_id, user_id, status, mode,
                started_at_ms, ended_at_ms, duration_ms, created_at_ms, updated_at_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "trace-1",
                "turn-1",
                "session-1",
                "user-1",
                "completed",
                "agent_loop",
                1000,
                1400,
                400,
                1000,
                1400,
            ),
        )
        connection.execute(
            """
            INSERT INTO trace_spans (
                span_id, trace_id, turn_id, parent_span_id, node_type,
                name, status, iteration, started_at_ms, ended_at_ms,
                duration_ms, created_at_ms, updated_at_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "iteration-1",
                "trace-1",
                "turn-1",
                None,
                "iteration",
                "Iteration 1",
                "completed",
                1,
                1050,
                1350,
                300,
                1050,
                1350,
            ),
        )
        connection.execute(
            """
            INSERT INTO trace_spans (
                span_id, trace_id, turn_id, parent_span_id, node_type,
                name, status, started_at_ms, ended_at_ms, duration_ms,
                created_at_ms, updated_at_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "llm-1",
                "trace-1",
                "turn-1",
                "iteration-1",
                "llm_call",
                "gpt-test",
                "ok",
                1100,
                1300,
                200,
                1100,
                1300,
            ),
        )
        connection.execute(
            """
            INSERT INTO trace_llm_calls (
                span_id, trace_id, turn_id, provider, model,
                input_tokens, output_tokens, reasoning_tokens,
                request_preview, response_preview
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "llm-1",
                "trace-1",
                "turn-1",
                "openai",
                "gpt-test",
                12,
                2,
                1,
                "Reply only with received.",
                "Received.",
            ),
        )
        connection.execute(
            """
            INSERT INTO run_plans (
                plan_id, run_id, session_id, version, required, status,
                plan_json, created_at_ms, updated_at_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "plan-1",
                "run-1",
                "session-1",
                1,
                1,
                "active",
                json.dumps(
                    {
                        "plan_id": "plan-1",
                        "run_id": "run-1",
                        "session_id": "session-1",
                        "version": 1,
                        "required": True,
                        "status": "active",
                        "items": [{"id": "todo-1", "content": "Inspect", "status": "in_progress"}],
                        "created_at_ms": 1000,
                        "updated_at_ms": 1000,
                    }
                ),
                1000,
                1000,
            ),
        )
        connection.commit()

    service = ChatTraceReadService()
    service._runtime_trace_db_path = db_path

    detail = service.get_trace_snapshot(
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
    )
    activity = service.get_turn_activity_map(
        user_id="user-1",
        session_id="session-1",
    )

    assert detail is not None
    snapshot = detail.to_dict()
    assert snapshot["mode"] == "agent_run"
    assert snapshot["root"]["metadata"]["canonical_run_events"] is True
    assert snapshot["summary"]["plan_summary"]["steps"][0]["label"] == "Inspect"
    llm_node = snapshot["root"]["children"][0]["children"][0]
    assert llm_node["kind"] == "llm"
    assert llm_node["started_at"] == 1.1
    assert llm_node["ended_at"] == 1.3
    assert llm_node["metadata"]["duration_ms"] == 200
    assert llm_node["metadata"]["thinking_depth"] == "low"
    assert llm_node["metadata"]["request_preview"] == "Reply only with received."
    assert llm_node["metadata"]["response_preview"] == "Received."
    assert llm_node["metadata"]["input"] == {"preview": "Reply only with received."}
    assert llm_node["metadata"]["output"] == {"preview": "Received."}
    assert activity["turn-1"]["status"] == "completed"


_ROW_SCOPE = {"trace_id": "trace-1", "turn_id": "turn-1"}


def test_enrichment_uses_tool_call_identity_and_redacts_cancelled_drafts() -> None:
    snapshot = project_run_events(
        [
            _event(1, AgentRunEventType.RUN_STARTED),
            _event(
                2,
                AgentRunEventType.MODEL_OUTPUT,
                step_index=1,
                payload={"llm_trace": {"span_id": "llm-1", "model": "gpt-test"}},
            ),
            _event(
                3,
                AgentRunEventType.TOOL_CALL_REQUESTED,
                step_index=1,
                payload={
                    "tool_calls": [
                        {"id": "call-1", "name": "lookup", "arguments": {"q": "Magi"}},
                        {"id": "call-2", "name": "lookup", "arguments": {"q": "other"}},
                    ]
                },
            ),
            _event(
                4,
                AgentRunEventType.TOOL_RESULT,
                step_index=1,
                payload={
                    "source": "lookup",
                    "status": "succeeded",
                    "span_id": "tool-1",
                    "metadata": {"tool_call_id": "call-1"},
                },
            ),
            _event(
                5,
                AgentRunEventType.TOOL_RESULT,
                step_index=1,
                payload={
                    "source": "lookup",
                    "status": "succeeded",
                    "span_id": "tool-2",
                    "metadata": {"tool_call_id": "call-2"},
                },
            ),
            _event(6, AgentRunEventType.RUN_CANCELLED, step_index=1),
        ],
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
    )
    assert snapshot is not None

    merged = enrich_projected_trace(
        snapshot, trace_id="trace-1",
        spans=[
            {
                **_ROW_SCOPE,
                "span_id": "iteration-1",
                "node_type": "iteration",
                "name": "Iteration 1",
                "status": "completed",
                "iteration": 1,
                "started_at_ms": 1100,
                "ended_at_ms": 1500,
            },
            {
                **_ROW_SCOPE,
                "span_id": "llm-1",
                "parent_span_id": "iteration-1",
                "node_type": "llm_call",
                "name": "gpt-test",
                "status": "completed",
                "started_at_ms": 1150,
                "ended_at_ms": 1250,
            },
            {
                **_ROW_SCOPE,
                "span_id": "tool-2",
                "parent_span_id": "iteration-1",
                "node_type": "tool_call",
                "name": "lookup",
                "status": "completed",
                "started_at_ms": 1400,
                "ended_at_ms": 1500,
            },
            {
                **_ROW_SCOPE,
                "span_id": "tool-1",
                "parent_span_id": "iteration-1",
                "node_type": "tool_call",
                "name": "lookup",
                "status": "completed",
                "started_at_ms": 1300,
                "ended_at_ms": 1400,
            },
        ],
        llm_calls=[
            {
                **_ROW_SCOPE,
                "span_id": "llm-1",
                "request_preview": "user request",
                "response_preview": "uncommitted response",
            }
        ],
        tool_calls=[
            {
                **_ROW_SCOPE,
                "span_id": "tool-2",
                "tool_call_id": "call-2",
                "tool_name": "lookup",
                "arguments_json": '{"q":"other"}',
                "result_preview": "second evidence",
                "result_json": '{"answer":"second"}',
            },
            {
                **_ROW_SCOPE,
                "span_id": "tool-1",
                "tool_call_id": "call-1",
                "tool_name": "lookup",
                "arguments_json": '{"q":"Magi"}',
                "result_preview": "tool evidence",
                "result_json": '{"answer":"found"}',
            },
        ],
    )

    assert merged == (1, 2)
    llm_node, *tool_nodes = snapshot.root.children[0].children
    by_id = {node.metadata["tool_call_id"]: node for node in tool_nodes}
    assert set(by_id) == {"call-1", "call-2"}
    tool_node = by_id["call-1"]
    assert llm_node.metadata["request_preview"] == "user request"
    assert "response_preview" not in llm_node.metadata
    assert "output" not in llm_node.metadata
    assert llm_node.result_preview == ""
    assert tool_node.metadata["tool_call_id"] == "call-1"
    assert tool_node.metadata["result_json"] == {"answer": "found"}
    assert tool_node.result_preview == "tool evidence"

    assert by_id["call-2"].metadata["result_json"] == {"answer": "second"}
    assert by_id["call-2"].result_preview == "second evidence"


def test_projection_distinguishes_unconfirmed_effects_from_policy_blocks() -> None:
    snapshot = project_run_events(
        [
            _event(1, AgentRunEventType.RUN_STARTED),
            _event(
                2,
                AgentRunEventType.RUN_BLOCKED,
                payload={"failure_reason": "uncertain_effect"},
            ),
        ],
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
    )

    assert snapshot is not None
    assert snapshot.summary.status == "uncertain"
    assert snapshot.root.error == "uncertain_effect"
    assert snapshot.summary.headline == "Outcome unconfirmed"

    blocked = project_run_events(
        [_event(1, AgentRunEventType.RUN_STARTED),
         _event(2, AgentRunEventType.RUN_BLOCKED, payload={"failure_reason": "authorization_changed"})],
        user_id="user-1", session_id="session-1", turn_id="turn-1",
    )
    assert blocked is not None
    assert blocked.summary.status == "blocked"
    assert blocked.summary.headline == "Run blocked"


def test_trace_does_not_promote_incomplete_or_unconfirmed_delivery():
    for delivery, expected in [("partial", "partial"), ("uncertain", "uncertain"), ("unknown", "blocked")]:
        trace = project_run_events(
            [_event(1, AgentRunEventType.RUN_STARTED),
             _event(2, AgentRunEventType.RUN_COMPLETED, payload={"delivery_status": delivery})],
            user_id="local_user", session_id="session-1", turn_id="turn-1",
        )
        assert trace is not None
        assert trace.summary.status == trace.root.status == expected


def test_journal_projection_counts_only_normalized_usage_and_keeps_zeroes():
    usage = {
        "input_tokens": 0, "output_tokens": 0, "prompt_tokens": 81, "completion_tokens": 42,
        "usage_available": True,
    }
    trace = project_run_events(
        [
            _event(1, AgentRunEventType.MODEL_ATTEMPT, step_index=1, payload=usage),
            _event(2, AgentRunEventType.MODEL_OUTPUT, step_index=1, payload={"llm_trace": usage}),
        ],
        user_id="user-1", session_id="session-1", turn_id="turn-1",
    )
    assert trace is not None
    assert trace.summary.total_input_tokens == trace.summary.total_output_tokens == 0
    output = trace.root.children[0].children[0]
    assert output.kind == "llm"
    assert output.metadata["input_tokens"] == output.metadata["output_tokens"] == 0


def _view(*events: AgentRunEvent):
    view = project_run_events(events, user_id="user-1", session_id="session-1", turn_id="turn-1")
    assert view is not None
    return view


def test_resume_reopens_a_suspended_journal_until_the_new_terminal_receipt() -> None:
    events = [
        _event(1, AgentRunEventType.RUN_STARTED),
        _event(2, AgentRunEventType.RUN_SUSPENDED),
        _event(3, AgentRunEventType.RUN_RESUMED),
        _event(4, AgentRunEventType.MODEL_OUTPUT, step_index=3),
    ]
    view = _view(*events)
    assert view.to_dict()["status"] == view.root.status == view.summary.status == "running"
    assert view.to_dict()["ended_at"] is None and view.root.ended_at is None
    assert view.summary.duration_seconds == 0.3
    finished = _view(*events, _event(5, AgentRunEventType.RUN_COMPLETED, payload={"delivery_status": "completed"}))
    assert finished.to_dict()["status"] == "completed" and finished.to_dict()["ended_at"] == 1.5


def test_repair_stays_open_until_its_own_outcome_across_steps() -> None:
    events = [
        _event(1, AgentRunEventType.RUN_STARTED),
        _event(2, AgentRunEventType.COMPLETION_REJECTED, step_index=1, payload={"repairable": True}),
        _event(3, AgentRunEventType.REPAIR_STARTED, step_index=1),
        _event(4, AgentRunEventType.REPAIR_STEP_STARTED, step_index=2),
    ]
    started = _view(*events)
    assert [n.status for n in started.root.children[0].children] == ["failed", "running"]
    events.extend([
        _event(5, AgentRunEventType.COMPLETION_REJECTED, step_index=2, payload={"repairable": True}),
        _event(6, AgentRunEventType.REPAIR_STARTED, step_index=2),
        _event(7, AgentRunEventType.REPAIR_STEP_STARTED, step_index=3),
        _event(8, AgentRunEventType.RUN_COMPLETED, step_index=3, payload={"delivery_status": "completed"}),
    ])
    ended = _view(*events)
    repairs = [n for step in ended.root.children for n in step.children if n.kind == "repair"]
    assert [(n.status, n.ended_at) for n in repairs] == [("failed", 1.5), ("completed", 1.8)]
    assert ended.summary.active_steps == 0
    assert ended.summary.completed_steps == 1


def test_terminal_child_outcomes_never_increment_completed_counts() -> None:
    for status in ("partial", "uncertain", "failed", "blocked", "cancelled"):
        view = _view(
            _event(1, AgentRunEventType.CHILD_STARTED, step_index=1, payload={"child_run_id": "c"}),
            _event(2, AgentRunEventType.CHILD_COMPLETED, step_index=2, payload={"child_run_id": "c", "status": status}),
        )
        assert [(step.status, step.ended_at) for step in view.root.children] == [(status, 1.2)]
        assert view.summary.completed_steps == 0
        assert view.summary.active_steps == 0
        assert view.summary.failed_steps == (2 if status == "failed" else 0)


def test_tool_projection_keeps_attempt_and_observed_effect_distinct() -> None:
    for effect, ok, expected in [
        ("attempting", False, "uncertain"), ("uncertain", True, "uncertain"),
        ("succeeded", False, "partial"), ("succeeded", True, "completed"),
        ("failed_no_effect", False, "failed"),
    ]:
        payload = {
            "metadata": {"tool_call_id": "call", "effect_state": effect}, "effect_state": effect,
            "status": "succeeded" if ok else "failed",
        }
        view = _view(_event(1, AgentRunEventType.TOOL_RESULT, step_index=1, payload=payload))
        step = view.root.children[0]
        assert step.status == step.children[0].status == expected
        assert step.children[0].metadata["effect_state"] == effect
        assert view.summary.completed_steps == (2 if expected == "completed" else 0)


def test_cancelled_parent_cannot_leave_a_planned_tool_running() -> None:
    payload = {"tool_calls": [{"id": "not-dispatched", "name": "send"}]}
    view = _view(
        _event(1, AgentRunEventType.TOOL_CALL_REQUESTED, step_index=1, payload=payload),
        _event(2, AgentRunEventType.RUN_CANCELLED, step_index=1),
    )
    step = view.root.children[0]
    assert step.status == step.children[0].status == "cancelled"
    assert view.summary.completed_steps == view.summary.active_steps == 0
    assert step.ended_at == 1.2


def test_terminal_parent_does_not_prove_unobserved_children_settled() -> None:
    events = [
        _event(1, AgentRunEventType.CHILD_STARTED, step_index=1, payload={"child_run_id": "local", "ownership": "parent"}),
        _event(2, AgentRunEventType.CHILD_STARTED, step_index=2, payload={"child_run_id": "bg", "ownership": "background"}),
        _event(3, AgentRunEventType.RUN_CANCELLED),
    ]
    view = _view(*events)
    assert view.to_dict()["status"] == "cancelled"
    assert [step.children[0].status for step in view.root.children] == ["uncertain", "running"]
    assert view.summary.completed_steps == 0
    assert view.summary.runtime_metrics["child_cancellations"] == 0


def test_unsettled_effect_at_cancellation_does_not_prove_no_dispatch() -> None:
    view = _view(
        _event(1, AgentRunEventType.TOOL_CALL_REQUESTED, step_index=1, payload={"tool_calls": [{"id": "send"}]}),
        _event(2, AgentRunEventType.TOOL_EFFECT_ADMITTED, step_index=1, payload={
            "tool_call_id": "send", "effect_class": "external_write",
        }),
        _event(3, AgentRunEventType.RUN_CANCELLED),
    )
    assert view.to_dict()["status"] == "cancelled"
    assert view.root.children[0].children[0].status == "uncertain"
    assert view.summary.active_steps == view.summary.completed_steps == 0


def test_trace_details_cannot_move_between_attempts_steps_or_branches() -> None:
    def answer(step: int, span: str | None) -> AgentRunEvent:
        return _event(
            step, AgentRunEventType.MODEL_OUTPUT, step_index=step,
            payload={"llm_trace": {"model": "answer", "provider": "test", "span_id": span}},
        )

    spans = [
        {**_ROW_SCOPE, "span_id": identity, "node_type": "llm_call", "iteration": step, "status": "ok", "name": "answer"}
        for identity, step in [("retry", 1), ("child", 1), ("actual", 1), ("next", 3), ("unknown", 4)]
    ]
    calls = [
        {**_ROW_SCOPE, "span_id": s["span_id"], "response_preview": f'{s["span_id"]} preview', "model": "answer"}
        for s in spans
    ]
    view = _view(answer(1, "actual"), answer(2, "missing"), answer(3, "next"), answer(4, None))
    merged = enrich_projected_trace(view, trace_id="trace-1", spans=spans, llm_calls=calls, tool_calls=[])
    assert merged == (2, 0)
    assert [row.children[0].result_preview for row in view.root.children] == [
        "actual preview", "", "next preview", "",
    ]
    assert "missing" not in json.dumps(view.to_dict())


def test_trace_tool_receipts_require_exact_spans_and_call_ids() -> None:
    events = [
        _event(step, AgentRunEventType.TOOL_RESULT, step_index=step, payload={
            "status": "succeeded", "source": "read_file", "metadata": {"tool_call_id": "reused"},
            "span_id": span_id,
        }) for step, span_id in enumerate(["first", "other-call", "third", "absent"], 1)
    ]
    spans = [
        {**_ROW_SCOPE, "span_id": name, "node_type": "tool_call", "iteration": step, "status": "completed", "name": "read_file"}
        for step, name in enumerate(["first", "other-call", "third", "wrong-run"], 1)
    ]
    calls = [
        {**_ROW_SCOPE, "span_id": s["span_id"], "result_preview": s["span_id"], "tool_name": "read_file",
         "tool_call_id": "foreign" if s["span_id"] == "other-call" else "reused"}
        for s in spans
    ]
    view = _view(*events)
    merged = enrich_projected_trace(view, trace_id="trace-1", spans=spans, llm_calls=[], tool_calls=calls)
    assert merged == (0, 2)
    assert [row.children[0].result_preview for row in view.root.children] == ["first", "", "third", ""]


def test_conflicting_detail_identity_cannot_overwrite_canonical_observations() -> None:
    view = _view(_event(1, AgentRunEventType.MODEL_OUTPUT, step_index=1, payload={"llm_trace": {
        "model": "answer", "provider": "test", "span_id": "authorized",
    }}))
    span = {**_ROW_SCOPE, "span_id": "authorized", "node_type": "llm_call", "iteration": 1, "status": "ok"}
    call = {**_ROW_SCOPE, "span_id": "authorized", "model": "answer", "response_preview": "private data"}
    for spans, calls in [
        ([span], [call, call]), ([span, span], [call]),
        ([dict(span, turn_id="foreign")], [call]), ([span], [dict(call, turn_id="foreign")]),
        ([dict(span, node_type="tool_call")], [call]),
        ([dict(span, status="error")], [call]),
        ([dict(span, trace_id="foreign")], [call]), ([span], [dict(call, trace_id="foreign")]),
        ([dict(span, run_id="foreign")], [call]), ([dict(span, iteration=2)], [call]),
    ]:
        assert enrich_projected_trace(view, trace_id="trace-1", spans=spans, llm_calls=calls, tool_calls=[]) == (0, 0)
        assert "private data" not in json.dumps(view.to_dict())


def test_duplicate_provenance_is_not_a_detail_link() -> None:
    view = _view(*[
        _event(
            index, AgentRunEventType.MODEL_OUTPUT, step_index=index,
            payload={"llm_trace": {"span_id": "shared"}},
        )
        for index in (1, 2)
    ])
    span = {**_ROW_SCOPE, "span_id": "shared", "node_type": "llm_call", "status": "ok"}
    call = {**_ROW_SCOPE, "span_id": "shared", "response_preview": "private data"}
    assert enrich_projected_trace(view, trace_id="trace-1", spans=[span], llm_calls=[call], tool_calls=[]) == (0, 0)
    assert "private data" not in json.dumps(view.to_dict())
    single = _view(_event(
        1, AgentRunEventType.MODEL_OUTPUT, step_index=1,
        payload={"llm_trace": {"span_id": "shared"}},
    ))
    assert enrich_projected_trace(
        single, trace_id="trace-1", spans=[span], llm_calls=[call], tool_calls=[{**call, "tool_call_id": "id"}],
    ) == (0, 0)
    assert "private data" not in json.dumps(single.to_dict())
