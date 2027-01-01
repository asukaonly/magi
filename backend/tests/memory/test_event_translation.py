from __future__ import annotations

import pytest

from magi.events.events import Event, EventTypes, EventLevel
from magi.events.domain_payloads import (
    SpanCompleted,
    TaskContext,
    ToolError,
    UserMessageReceived,
    AssistantResponseProduced,
    SourceEventEmitted,
)
from magi.memory.event_translation import translate
from magi.memory.evidence import classify_event_evidence, resolve_l2_policy
from magi.memory.event_contracts import MemoryDomain


@pytest.mark.parametrize("invocation", ["tool", "skill"])
@pytest.mark.parametrize(
    "success,level,error", [(True, EventLevel.INFO, None), (False, EventLevel.ERROR, "boom")]
)
def test_tool_invocation_translation_preserves_outcome_and_provenance(
    success, level, error, invocation
):
    from magi.events.tracing import TraceContext

    payload = SpanCompleted(
        span_id="span", trace_id="trace", parent_span_id="parent",
        node_type="tool_invocation" if invocation == "tool" else "skill_call", name="shell",
        status="ok" if success else "error", started_at_ms=1000, ended_at_ms=2000, duration_ms=1000,
        error=ToolError(type="ValueError", message=error) if error else None,
        result_preview=None, turn_id="turn-1",
        attributes={
            "user_id": "user-1", "session_id": "sess-1", "task_id": "task-1",
            "execution_time_ms": 12.5, "success": success,
            "tool_category": "external_tool", "args_summary": "ls -la",
            "result_summary": "ok" if success else None,
        },
    )
    ev = Event(
        type=EventTypes.SPAN_COMPLETED,
        data=payload,
        correlation_id="c1",
        event_id="invocation-event",
        causation_id="cause",
        trace_context=TraceContext("trace", "span", "parent"),
    )
    me = translate(ev)
    assert me is not None
    assert me.event_type == EventTypes.ACTION_EXECUTED
    assert me.source_item_id == ("shell" if invocation == "tool" else "skill:shell")
    assert me.session_id == "sess-1"
    assert me.task_id == "task-1"
    assert me.user_id == "user-1"
    assert me.metadata_json is not None
    assert me.metadata_json["duration_ms"] == 12.5
    assert me.metadata_json["input"] == "ls -la"
    assert me.metadata_json["output"] == ("ok" if success else None)
    assert me.metadata_json["error"] == error
    assert me.level == int(level)
    assert me.correlation_id == "c1"

    assert (me.event_id, me.causation_id, me.trace_id, me.span_id, me.parent_span_id) == (
        "invocation-event",
        "cause",
        "trace",
        "span",
        "parent",
    )
    assert translate(ev).event_id == me.event_id


@pytest.mark.parametrize(
    "payload_type,event_type,memory_type,author,domain",
    [
        (UserMessageReceived, EventTypes.USER_MESSAGE_RECEIVED, EventTypes.USER_MESSAGE, "user", MemoryDomain.USER_AUTHORED),
        (
            AssistantResponseProduced,
            EventTypes.ASSISTANT_RESPONSE_PRODUCED,
            EventTypes.AI_RESPONSE,
            "assistant",
            MemoryDomain.EXTERNAL_ACTIVITY,
        ),
    ],
)
def test_chat_translation_preserves_speaker_and_committed_identity(
    payload_type, event_type, memory_type, author, domain
):
    payload = payload_type(
        message_id="msg-1", content="message body", context=TaskContext("session-1", "turn-1", "task-1", "user-1")
    )
    me = translate(
        Event(
            type=event_type,
            data=payload,
            source="chat",
            timestamp=1700000000.0,
            event_id="event-1",
            correlation_id="corr-1",
        )
    )
    assert me is not None
    assert (me.event_type, me.content, me.author_type, me.memory_domain) == (
        memory_type,
        "message body",
        author,
        domain,
    )
    assert (me.event_id, me.correlation_id, me.session_id, me.turn_id, me.task_id, me.user_id) == (
        "event-1",
        "corr-1",
        "session-1",
        "turn-1",
        "task-1",
        "user-1",
    )
    assert me.timestamp == me.created_at == 1700000000.0


def test_recall_feedback_stays_conversational_and_cannot_feed_cognition():
    payload = UserMessageReceived(
        message_id="msg-2", content="That record is irrelevant here.",
        context=TaskContext("s", "t", None, "u"),
        interaction_kind="recall_feedback",
        metadata={"author_type": "user"},
    )

    me = translate(Event(type=EventTypes.USER_MESSAGE_RECEIVED, data=payload))

    assert me is not None
    assert me.event_type == EventTypes.USER_MESSAGE
    assert me.memory_domain == MemoryDomain.INTERACTION
    assert me.cognition_eligible is False
    assert me.metadata_json == {"interaction_kind": "recall_feedback"}
    classification = classify_event_evidence(me)
    policy = resolve_l2_policy(classification)
    assert classification.evidence_class == "user_request"
    assert classification.reason_code == "user_recall_feedback_interaction"
    assert policy.l1_retrieval_scope == "conversation_only"
    assert policy.allow_graph_write is False
    assert policy.allow_assertion_write is False


def test_first_context_metadata_and_l2_priority_hints_survive_translation():
    first_context = {
        "question_id": "recent_feeling",
        "question_text": "最近有哪件小事，让你心情有一点变化？",
    }
    payload = UserMessageReceived(
        message_id="msg-3", content="我最近失恋了，你能陪我聊聊吗？",
        context=TaskContext("s", "t", None, "u"),
        interaction_kind="first_context_story",
        metadata={
            "first_context": first_context,
            "l2_batch_owner": "bootstrap:u:test",
            "l2_batch_max_events": 1,
            "l2_batch_max_estimated_tokens": 128,
            "l2_batch_min_ready_events": 1,
            "l2_batch_max_wait_seconds": 1.0,
            "untrusted": "drop-me",
        },
    )

    memory_event = translate(
        Event(type=EventTypes.USER_MESSAGE_RECEIVED, data=payload, source="chat")
    )

    assert memory_event is not None
    assert memory_event.metadata_json == {
        "interaction_kind": "first_context_story",
        "first_context": first_context,
    }
    classification = classify_event_evidence(memory_event)
    policy = resolve_l2_policy(classification)
    assert classification.evidence_class == "user_utterance"
    assert classification.reason_code == "user_utterance"
    assert policy.l1_retrieval_scope == "review_required"
    assert not policy.allow_graph_write
    assert not policy.allow_assertion_write


def test_unknown_event_type_returns_none():
    me = translate(Event(type="NeverHeardOf", data=None))
    assert me is None


@pytest.mark.parametrize("name", [
    EventTypes.USER_MESSAGE, EventTypes.AI_RESPONSE, EventTypes.ACTION_EXECUTED, EventTypes.TASK_COMPLETED,
    "ToolInvocationCompleted", "SkillInvocationCompleted", "Unknown",
])
def test_unsubscribed_events_cannot_bypass_domain_projection(name):
    assert translate(Event(type=name, data={"content": "raw", "user_id": "u"})) is None


def test_completed_tool_span_retains_admitted_payload_and_provenance():
    sp = SpanCompleted(
        span_id="s1",
        trace_id="t1",
        parent_span_id=None,
        node_type="tool_invocation",
        name="shell",
        status="ok",
        started_at_ms=1000,
        ended_at_ms=1150,
        duration_ms=150,
        error=None,
        result_preview="ok",
        turn_id="turn-1",
        attributes={
            "tool_name": "shell",
            "tool_category": "external_tool",
            "success": True,
            "execution_time_ms": 150,
            "started_at": 1.0,
            "finished_at": 2.0,
            "args_summary": "ls -la",
            "result_summary": "ok",
            "session_id": "sess-1",
            "user_id": "user-1",
        },
    )
    from magi.events.tracing import TraceContext

    ev = Event(
        type=EventTypes.SPAN_COMPLETED,
        data=sp,
        correlation_id="c1",
        event_id="span-event",
        causation_id="cause",
        trace_context=TraceContext("trace", "span", "parent"),
    )
    me = translate(ev)
    assert me is not None
    assert me.event_type == EventTypes.ACTION_EXECUTED
    assert me.source_item_id == "shell"
    assert me.session_id == "sess-1"
    assert me.user_id == "user-1"
    assert me.metadata_json["duration_ms"] == 150
    assert me.metadata_json["input"] == "ls -la"

    assert (me.event_id, me.causation_id, me.trace_id, me.span_id, me.parent_span_id) == (
        "span-event",
        "cause",
        "trace",
        "span",
        "parent",
    )


def test_span_completed_other_node_types_skip():
    for node_type in ("span", "llm_call", "capability_resolution", "turn", "task_lifecycle", "tool_call"):
        sp = SpanCompleted(
            span_id="s",
            trace_id="t",
            parent_span_id=None,
            node_type=node_type,
            name="x",
            status="ok",
            started_at_ms=0,
            ended_at_ms=0,
            duration_ms=0,
            error=None,
            result_preview=None,
            turn_id=None,
        )
        ev = Event(type=EventTypes.SPAN_COMPLETED, data=sp)
        assert translate(ev) is None


@pytest.mark.parametrize("node", ["skill_call", "tool_invocation"])
@pytest.mark.parametrize("status,attributes", [
    ("cancelled", {"success": True}),
    ("error", {"success": True}),
    ("ok", {}),
    ("ok", {"success": "false"}),
])
def test_only_an_explicit_success_in_a_completed_invocation_counts(node, status, attributes):
    from magi.memory.l4.storage.serialization import extract_skill_identity

    span = SpanCompleted(
        span_id="span", trace_id="trace", parent_span_id=None, node_type=node, name="demo",
        status=status, started_at_ms=1000, ended_at_ms=1001, duration_ms=1, turn_id="t",
        error=None, result_preview=None, attributes=attributes,
    )
    projected = translate(Event(type=EventTypes.SPAN_COMPLETED, data=span))
    assert projected.level == EventLevel.ERROR
    assert extract_skill_identity(projected)["success"] is False


def test_source_main_path_uses_build_source_memory_event():
    """Only the source gateway projects source-owned records."""
    from magi_plugin_sdk.sources import SourceMemoryPolicy

    payload = SourceEventEmitted(
        source_name="screen_time",
        payload={},
        context=TaskContext(None, None, None, "user-1"),
        source_id="screen_time",
        output_dict={
            "source_type": "external_activity",
            "source_item_id": "win-app-foo",
            "occurred_at": 1700.0,
            "captured_at": 1700.5,
            "domain_payload": {},
            "raw_payload_ref": None,
            "provenance": {},
            "tags": [],
            "entities": [],
            "content_blocks": [],
        },
        metadata_dict={},
        policy_dict=SourceMemoryPolicy().to_dict(),
        projection_dict={
            "title": "T",
            "summary": "S",
            "content": "C",
            "embedding_head": "H",
            "metadata": {},
        },
        occurred_at=1700.0,
        owner_user_id="user-1",
        idempotency_key="ik-1",
    )
    from magi.memory.source_event_projection import build_source_memory_event

    me = build_source_memory_event(payload, event_id="evt-X", correlation_id="corr-X")
    assert translate(Event(type=EventTypes.SOURCE_EVENT_EMITTED, data=payload)) is None
    assert me is not None
    assert me.event_id == "evt-X"
    assert me.correlation_id == "corr-X"
    assert me.event_type == "SOURCE_EVENT"
    assert me.source == "external_activity"
    assert me.idempotency_key == "ik-1"
    assert me.user_id == "user-1"
