"""Memory evidence must survive the production tool-message boundary."""

from copy import deepcopy
import json

import pytest
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import AsyncMock

from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
from magi.agent.execution.function_calling.responses import FunctionCallingResponseMixin
from magi.agent.execution.function_calling.types import ToolCallResult
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.recall_events import govern_recall_events
from magi.memory.recall_events import read_recall_event
from magi.memory.retrieval_projection import project_historical_recall
from magi.memory.hybrid_retrieval.timeline_condense import build_timeline_summary


def deliver(recall, *, budget=24_000):
    result = ToolCallResult(
        tool_call_id="recall-1", tool_name="memory_query", success=True,
        data={"recall": recall, "trace": {"private": "diagnostics"}},
    )
    message = FunctionCallingPostprocessor(max_payload_chars=budget).project_tool_result(
        "memory_query", result, evidence_ref="retrieval-1",
    ).message
    assert len(message["content"]) <= budget
    assert "diagnostics" not in message["content"]
    return json.loads(message["content"])["data"]["recall"]


def _fact_recall(strategy="answer", support="direct", limitation=""):
    quote = "雨天会改去北码头"
    return {
        "status": "found", "summary": quote,
        "answerability": "sufficient" if strategy == "answer" else "partial",
        "insufficient_evidence": strategy != "answer",
        "findings": [{"memory_ref": "dock", "statement": f"当时的安排是{quote}。"}],
        "answering_hints": {"prefer_direct_findings": True, "fact_guidance": {
            "strategy": strategy, "missing": [limitation] if limitation else [],
            "facts": [{
                "memory_ref": "dock", "quote": f"当时的安排是{quote}。", "value": "北码头",
                "support": support, "limitation": limitation,
            }],
        }},
    }


def _hints(text):
    line = next(line for line in text.splitlines() if line.startswith("answering_hints: "))
    return json.loads(line.removeprefix("answering_hints: "))


@pytest.mark.parametrize(("strategy", "support", "limit", "action", "constraint"), [
    ("answer", "direct", "", "Use only", ""),
    ("qualify", "conditional", "identity_uncertain", "conditions explicit", "may be different"),
    ("qualify", "contextual", "outcome_unconfirmed", "conditions explicit", "does not prove"),
    ("clarify", "conditional", "conflicting_records", "ask one question", "Do not choose"),
    ("abstain", "contextual", "no_reliable_evidence", "Do not guess", "No reliable evidence"),
])
def test_factual_answer_strategy_reaches_model(strategy, support, limit, action, constraint):
    recall = _fact_recall(strategy, support, limit)
    original = deepcopy(recall)
    rendered = deliver(recall)
    guidance = _hints(rendered)["fact_guidance"]
    assert guidance["strategy"] == strategy and action in guidance["instruction"]
    assert constraint in guidance["limits"].get(limit, "")
    assert "Never show internal labels" in rendered
    assert "Answer each supported part in one short sentence" not in rendered
    assert "invoke the actual tool" not in rendered
    assert not guidance["usable"]
    assert recall == original


@pytest.mark.parametrize("cause", [
    "omitted", "clipped", "mismatched", "corrected", "merged", "duplicate", "chunk", "feedback", "source",
])
def test_undelivered_or_invalid_original_never_authorizes_a_direct_answer(cause):
    recall = _fact_recall()
    finding = recall["findings"][0]
    if cause == "omitted":
        finding["source_ref"] = {"identity": "x" * 4000}
        recall["findings"].append({"memory_ref": "other", "statement": "Another shorter record"})
    elif cause == "clipped":
        finding["statement"] = "x" * 2200 + finding["statement"]
    elif cause == "mismatched":
        finding["statement"] = "A different statement"
    elif cause == "corrected":
        finding["correction_status"] = "later_corrected"
    elif cause == "merged":
        recall["findings"].insert(0, {**finding, "memory_ref": "other"})
    elif cause == "duplicate":
        recall["findings"].append(dict(finding))
    elif cause == "feedback":
        finding["feedback_ref"] = "event:someone-else"
    elif cause == "source":
        finding["source_ref"] = {"event_id": "someone-else"}
    else:
        finding["read"] = {"offset": 500, "next_offset": None}
    rendered = deliver(recall, budget=2300 if cause == "omitted" else 24_000)
    hints = _hints(rendered)
    assert hints["fact_guidance"]["strategy"] == "abstain"
    assert hints["fact_guidance"]["facts"] == []
    assert hints["prefer_direct_findings"] is False
    assert 'answerability: "sufficient"' not in rendered
    assert "雨天会改去北码头" not in rendered
    if cause == "omitted":
        # An unrelated candidate cannot substitute for the omitted answer.
        assert "Another shorter record" not in rendered


def _deliver_with_citations(recall, *, budget=24_000):
    mixin = FunctionCallingResponseMixin()
    mixin.postprocessor = FunctionCallingPostprocessor(max_payload_chars=budget)
    result = ToolCallResult("one", "memory_query", True, data={
        "recall": recall,
        "assistant_payload": {"recalled_memories": [{"statement": "unbound content"}]},
        "asset_refs": [{"asset_ref_id": "unbound"}],
    }, model_text="unbound preview")
    message = mixin.postprocessor.project_tool_result("memory_query", result, evidence_ref="example").message
    return (
        json.loads(message["content"])["data"]["recall"],
        mixin._extract_assistant_message_payload_from_tool_results([result]),
    )


@pytest.mark.parametrize("strategy", ["answer", "qualify", "clarify", "abstain"])
def test_reviewed_questions_only_deliver_bound_originals_and_assets(strategy):
    recall = _fact_recall(strategy)
    recall["findings"][0].update(
        feedback_ref="event:dock",
        timeline=[{"summary": "unbound timeline"}],
        conversation_context=[{"statement": "unbound neighbor"}],
    )
    recall["findings"].insert(0, {"memory_ref": "other", "statement": "unbound candidate"})
    recall["asset_refs"] = [
        {"event_id": "dock", "display_name": "right image", "asset_ref_id": "right"},
        {"event_id": "other", "display_name": "unbound image", "asset_ref_id": "other"},
    ]
    original = deepcopy(recall)
    text, payload = _deliver_with_citations(recall)
    assert recall == original
    assert "unbound" not in text and "unbound" not in str(payload)
    assert _hints(text)["fact_guidance"]["strategy"] == strategy
    if strategy == "abstain":
        assert "北码头" not in text and "right image" not in text
        assert not payload.get("recalled_memories") and not payload.get("asset_refs")
    else:
        assert "当时的安排是雨天会改去北码头。" in text and "right image" in text
        assert [item["feedback_ref"] for item in payload["recalled_memories"]] == ["event:dock"]
        assert [item["event_id"] for item in payload["asset_refs"]] == ["dock"]


def test_budget_omission_removes_citation_and_asset_but_keeps_independent_answer():
    recall = _fact_recall()
    recall["findings"][:0] = [
        {"memory_ref": "other", "statement": "unrelated"},
        {"memory_ref": "large", "statement": "large original", "source_ref": {"identity": "x" * 6000}},
    ]
    recall["pagination"] = {"offset": 4, "returned": 3, "next_offset": 7}
    recall["asset_refs"] = [{"event_id": "large", "asset_ref_id": "hidden", "display_name": "unseen"}]
    recall["answering_hints"]["fact_guidance"]["facts"].append(
        {"memory_ref": "large", "quote": "large original", "value": "original", "support": "direct", "limitation": ""},
    )
    text, payload = _deliver_with_citations(recall, budget=3500)
    assert "unseen" not in text and "large original" not in text
    assert "北码头" in text and '"next_offset": 5' in text
    assert _hints(text)["fact_guidance"]["strategy"] == "qualify"
    assert not payload.get("asset_refs")
    assert [item["statement"] for item in payload["recalled_memories"]] == ["当时的安排是雨天会改去北码头。"]


def test_missing_second_reference_limits_reply_to_delivered_part():
    recall = _fact_recall()
    recall["answering_hints"]["fact_guidance"]["facts"].append(
        {"memory_ref": "absent", "quote": "hidden detail", "value": "detail", "support": "direct", "limitation": ""},
    )
    rendered = deliver(recall)
    guidance = _hints(rendered)["fact_guidance"]
    assert guidance["strategy"] == "qualify" and "hidden detail" not in rendered
    assert [fact["memory_ref"] for fact in guidance["facts"]] == ["dock"]
    assert guidance["missing"] == ["undelivered_evidence"]


def test_replay_with_a_smaller_window_cannot_keep_a_dangling_verdict():
    result = ToolCallResult("recall", "memory_query", True, data={"recall": _fact_recall()})
    original = FunctionCallingPostprocessor().project_tool_result("memory_query", result, evidence_ref="test").message
    content, changed = FunctionCallingPostprocessor(max_payload_chars=512).compact_tool_message_content(
        original["content"],
    )
    assert changed and len(content) <= 512
    assert "delivery=unavailable" in content and "雨天会改去北码头" not in content
    assert "fact_guidance" not in content


@pytest.mark.parametrize("body", ["中" * 1400, '\\"\n' * 350])
def test_long_recall_keeps_whole_records_and_reports_delivery(body):
    recall = {
        "status": "found", "query_mode": "cross_session",
        "findings": [
            {"kind": "event", "statement": f"START-{i:02} {body} END-{i:02}", "author_type": "user"}
            for i in range(30)
        ],
        "coverage": {"can_claim_total": False},
    }
    original = deepcopy(recall)
    rendered = deliver(recall)
    delivery = json.loads(next(line.removeprefix("delivery: ") for line in rendered.splitlines() if line.startswith("delivery: ")))
    count = delivery["returned"]["findings"]
    assert 5 < count < 30
    assert delivery["omitted"]["findings"] == 30 - count
    assert delivery["partial"] is True
    for i in range(count):
        assert f"START-{i:02}" in rendered and f"END-{i:02}" in rendered
    assert "Assistant suggestions are not user decisions" in rendered
    assert "representative, not exhaustive" in rendered
    assert recall == original


def test_oversized_record_does_not_starve_later_short_record():
    rendered = deliver({
        "status": "found",
        "findings": [
            {"kind": "event", "statement": "too-large", "source_ref": {"identity": "x" * 8000}},
            {"kind": "event", "statement": "The later correction: do not book."},
        ],
    }, budget=2500)
    assert "too-large" not in rendered
    assert "The later correction: do not book." in rendered
    assert '"findings": 1' in rendered


def test_governance_metadata_overflow_fails_without_exposing_evidence():
    rendered = deliver({
        "status": "found", "answerability": {"reason": "x" * 5000},
        "findings": [{"kind": "event", "statement": "must not escape"}],
    }, budget=512)
    assert "delivery=unavailable" in rendered
    assert "Do not infer absence" in rendered
    assert "must not escape" not in rendered


def test_unknown_finding_kind_is_not_silently_lost():
    assert "Prior experience" in deliver({
        "status": "found", "findings": [{"kind": "experience", "statement": "Prior experience"}],
    })


@pytest.mark.asyncio
async def test_governed_neighbors_reach_chat_with_speaker_correction_and_timeline():
    memory = SimpleNamespace(l2=SimpleNamespace(
        db_path="memory.db", active_correction_evidence_event_ids=AsyncMock(return_value={"old"}),
    ))
    events = [
        {"event_id": key, "content": content, "timestamp": index + 1,
         "user_id": "owner", "session_id": "past", "source": "chat", "author_type": speaker,
         "l1_retrieval_scope": "fact_authoritative" if speaker == "user" else "conversation_only",
         "evidence_class": "user_self_report" if speaker == "user" else "assistant_freeform"}
        for index, (key, content, speaker) in enumerate([
            ("old", "Book on Friday.", "assistant"),
            ("hit", "Agreed, but only if the fare is refundable.", "user"),
            ("update", "Correction: do not book; the plan is cancelled.", "user"),
        ])
    ]
    request = RetrievalQuery(query="Resume the travel plan", user_id="owner")
    governed = await govern_recall_events(memory, events, request, time_range={}, historical=True)
    bundle = {"hit_event_ids": ["hit"], "answer_events": governed, "events": governed}
    payload = RetrievalPayload(
        l1_events=[events[1]], l1_evidence_bundles=[bundle],
        l1_timeline_summary=build_timeline_summary(question=request.query, evidence_bundles=[bundle]),
        resolved_mode="episode_recall",
    )
    rendered = deliver(asdict(project_historical_recall(payload=payload, request=request)))
    assert "only if the fare is refundable" in rendered
    assert "the plan is cancelled" in rendered
    assert "speaker=assistant" in rendered and "speaker=user" in rendered
    assert "later corrected" in rendered
    assert "Timeline navigation" in rendered


@pytest.mark.asyncio
async def test_expanded_evidence_obeys_scope_and_fails_closed():
    base = {"event_id": "ok", "content": "visible", "timestamp": 10, "user_id": "owner",
            "source": "chat", "l1_retrieval_scope": "fact_authoritative"}
    memory = SimpleNamespace(l2=SimpleNamespace(
        db_path="memory.db", active_correction_evidence_event_ids=AsyncMock(return_value={"corrected"}),
    ))
    events = [base, *[{**base, "event_id": name, **change} for name, change in [
        ("other-user", {"user_id": "other"}), ("other-source", {"source": "mail"}),
        ("deleted", {"deleted_at": 1}), ("runtime", {"l1_retrieval_scope": "none"}),
        ("out-of-range", {"timestamp": 30}), ("corrected", {}),
    ]]]
    request = RetrievalQuery(query="test", user_id="owner", source_filters=["chat"])
    governed = await govern_recall_events(memory, events, request, time_range={"end": 20}, historical=False)
    assert [event["event_id"] for event in governed] == ["ok"]
    memory.l2.active_correction_evidence_event_ids.side_effect = RuntimeError("unavailable")
    assert await govern_recall_events(memory, events, request, time_range={}, historical=True) == []


@pytest.mark.parametrize("limit", [1, 20, 40])
def test_requested_breadth_reaches_chat_instead_of_fixed_layer_ceiling(limit):
    payload = RetrievalPayload(l1_events=[
        {"evidence_class": "external_observation", "event_id": f"e{i}", "content": f"Recorded item {i:02}", "score": 0.9}
        for i in range(50)
    ])
    recall = project_historical_recall(payload=payload, request=RetrievalQuery(
        query="List recorded items", query_mode="cross_session", limit=limit,
    ))
    assert len(recall.findings) == limit
    rendered = deliver(asdict(recall))
    assert f"Recorded item {limit - 1:02}" in rendered
    assert payload.trace["projection_budget"] == {"candidates": 50, "limit": limit, "selected": limit}


def test_delivery_continuation_does_not_skip_budget_omissions():
    rendered = deliver({
        "status": "found", "pagination": {"offset": 20, "next_offset": 40},
        "findings": [{"kind": "event", "statement": f"Record {i} " + "中" * 1000, "memory_ref": f"e{i}"} for i in range(20)],
    }, budget=5000)
    page = json.loads(next(line.removeprefix("pagination: ") for line in rendered.splitlines() if line.startswith("pagination: ")))
    assert 20 < page["next_offset"] < 40
    assert "omitted_memory_refs" in rendered
    assert "read_event_id=memory_ref" not in rendered  # Complete short records need no excerpt warning.


def test_original_chunk_survives_real_projection_and_tool_message():
    content = "START " + "原文" * 2500 + " END only if refundable."
    recall = project_historical_recall(payload=RetrievalPayload(l1_events=[{
        "event_id": "original", "evidence_class": "user_self_report", "content": content, "author_type": "user",
        "read": {"offset": 0, "next_offset": 6000, "total_chars": 9000},
    }], resolved_mode="episode_recall"), request=RetrievalQuery(query="read", read_event_id="original"))
    rendered = deliver(asdict(recall))
    assert content in rendered
    assert 'memory_ref="original"' in rendered
    assert '"next_offset": 6000' in rendered


@pytest.mark.asyncio
@pytest.mark.parametrize("time_range", [{"relative": "invalid"}, {"unexpected": 42}])
async def test_original_read_rejects_unrecognized_time_constraints(time_range):
    memory = SimpleNamespace(l1=SimpleNamespace(query_events=AsyncMock()))
    with pytest.raises(ValueError, match="Invalid time constraint"):
        await read_recall_event(memory, RetrievalQuery(
            query="Read the original", user_id="owner", read_event_id="reference", time_range=time_range,
        ))
    memory.l1.query_events.assert_not_awaited()


@pytest.mark.parametrize(("value", "visible"), [
    ("北码头", True), ("南码头", False), ("当时的安排是雨天会改去北码头", False), ("", False), (42, False),
])
def test_only_a_literal_from_the_bound_quote_reaches_the_model(value, visible):
    recall = _fact_recall()
    recall["answering_hints"]["fact_guidance"]["facts"][0]["value"] = value
    hints = _hints(deliver(recall))["fact_guidance"]
    if visible:
        fact, = hints["facts"]
        assert fact["value"] == value and value in fact["quote"]
    else:
        assert hints["strategy"] == "abstain" and not hints["facts"]


def test_a_direct_quote_cannot_omit_a_condition_or_negation():
    recall = _fact_recall()
    recall["findings"][0]["statement"] = "并不是" + recall["findings"][0]["statement"]
    text, payload = _deliver_with_citations(recall)
    assert _hints(text)["fact_guidance"]["strategy"] == "abstain"
    assert "北码头" not in text and not payload.get("recalled_memories")


@pytest.mark.parametrize(("support", "limit"), [
    ("contextual", "detail_missing"), ("direct", "identity_uncertain"), ("conditional", "outcome_unconfirmed"),
])
def test_unconfirmed_detail_has_no_direct_literal(support, limit):
    recall = _fact_recall("qualify", support, limit)
    recall["answering_hints"]["fact_guidance"]["facts"][0]["value"] = "北码头"
    fact = _hints(deliver(recall))["fact_guidance"]["facts"][0]
    assert "value" not in fact and "北码头" in fact["quote"]

@pytest.mark.parametrize("change", ["partial", "truncated", "corrected", "omitted", "conflict"])
def test_unreliable_originals_do_not_invite_downstream_use(change):
    recall = _fact_recall()
    recall.update(query_mode="exact_fact", answering_hints={})
    row = recall["findings"][0]
    if change == "partial":
        recall.update(insufficient_evidence=True, answerability="partial")
    elif change == "truncated":
        row["truncated"] = True
    elif change == "corrected":
        row["correction_status"] = "later_corrected"
    elif change == "omitted":
        recall["findings"].append({"memory_ref": "extra", "statement": "omitted", "source_ref": {"identity": "x" * 10000}})
    else:
        recall.update(status="conflicted")
    rendered = deliver(recall, budget=3000)
    assert "invoke the actual tool" not in rendered
    assert "Do not act on unresolved details" in rendered


def test_only_full_packed_originals_receive_versioned_release_keys():
    from magi.agent.execution.evidence import ToolExecutionEvidence
    from magi.memory.evidence.released import record_key

    first = dict(kind="event", memory_ref="reference", statement="My booking code is B-123.", updated_at=53)
    second = dict(first, memory_ref="other", statement="My address is in the adjoining building.")
    tool = ToolCallResult("read", "memory_query", True, data={"recall": {"findings": [first, second]}})

    def observe(**limits):
        return FunctionCallingPostprocessor(**limits).project_tool_result("memory_query", tool, evidence_ref="read")

    observation = observe(max_items=1)
    assert observation.released_records == (record_key(first),)
    assert record_key(dict(first, updated_at=54)) not in observation.released_records
    assert record_key(dict(first, correction_status="later_corrected")) not in observation.released_records
    assert not observe(max_payload_chars=512).released_records
    assert not observe(max_text_chars=8).released_records
    for change in ({"read": {"offset": 3}}, {"feedback_ref": "event:other"}, {"truncated": True}):
        tool.data = {"recall": {"findings": [dict(first, **change)]}}
        assert not observe().released_records
    tool.data = {"recall": {"findings": [first]}}
    tool.model_text = "Unsupported custom explanation"
    assert not observe().released_records
    receipt = ToolExecutionEvidence(
        "memory_query", True, "read_only", "read_only", released_records=observation.released_records,
    )
    assert ToolExecutionEvidence.from_dict(receipt.to_dict()) == receipt
    assert "B-123" not in str(receipt.to_ref().to_dict())


@pytest.mark.parametrize("case", [
    "verified", "different_persona", "neighbor_only", "truncated", "missing_anchor", "mismatch", "partial", "budget",
])
def test_reply_evidence_is_delivered_as_a_pair_but_cites_the_assistant(case):
    common = dict(kind="event", source="chat", source_layer="L1", status="active")
    reply = dict(
        **common, memory_ref="b", feedback_ref="event:b", statement="Bring the warranty.",
        author_type="assistant", evidence_semantics="historical_record", chat_relation="same_turn_reply",
        attribution=dict(role="assistant", basis="assistant_reply", participation="current_persona"),
    )
    anchor = dict(
        **common, memory_ref="a", feedback_ref="event:a", statement="Repairing the camera.", author_type="user",
        timeline=[{"summary": "unbound excerpt"}],
        conversation_context=[reply, {"statement": "unbound neighbor", "chat_relation": "continues"}],
    )
    recall = dict(
        status="found", answerability="sufficient", insufficient_evidence=case == "partial",
        summary="unbound summary", findings=[anchor], answering_hints={"dialogue_target": "reply"},
    )
    if case == "different_persona":
        reply["attribution"]["participation"] = "archive_only"
    elif case == "neighbor_only":
        reply["chat_relation"] = "continues"
    elif case == "truncated":
        reply["read"] = {"next_offset": 1000}
    elif case == "mismatch":
        reply["source_ref"] = {"event_id": "other"}
    elif case == "missing_anchor":
        anchor["truncated"] = True
    elif case == "budget":
        anchor["source_ref"] = {"identity": "x" * 5000}
        recall["pagination"] = {"offset": 4, "returned": 1, "next_offset": None}
    original = deepcopy(recall)
    text, payload = _deliver_with_citations(recall, budget=3500)
    assert recall == original
    assert "unbound" not in text and "unbound" not in str(payload)
    if case == "verified":
        assert anchor["statement"] in text and reply["statement"] in text
        citation, = payload["recalled_memories"]
        assert citation["evidence_event_ids"] == ["b"]
        assert citation["feedback_ref"] == "event:b"
    else:
        assert reply["statement"] not in text and anchor["statement"] not in text
        assert not payload.get("recalled_memories")
        assert 'answerability: "sufficient"' not in text
