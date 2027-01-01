"""Check original binding, identity, release ordering and absence of a verdict."""

import pytest

from magi.memory.fact_guidance import FactLimit, assess_recall, bind_details
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.retrieval_projection import project_historical_recall


def originals(*statements):
    return [
        {"evidence_class": "external_observation", "event_id": str(i), "content": text, "timestamp": 100,
         "retrieval_trace": {"vector_rank": 1, "vector_relevance": 0.11}}
        for i, text in enumerate(statements)
    ]


def page(events):
    return [
        {"kind": "event", "memory_ref": event["event_id"], "statement": event["content"], "_rank": i}
        for i, event in enumerate(events)
    ]


def reviewed(events, *details):
    review = bind_details({
        "complete": True, "usable": False,
        "support": [
            {"idx": index, "slot": slot, "relation": "direct", "value": value, "format": "text"}
            for slot, (index, value) in enumerate(details, 1)
        ],
    }, events, content_cap=4000)
    return {"fact_verification": review}


def assess(events, trace, findings):
    request = RetrievalQuery(query="Where was the appointment?", for_finding_projection=True)
    return assess_recall(request, trace, findings, events=events, order=True)


@pytest.mark.parametrize("trace", [
    {}, {"grounding_filter": {"applied": True, "kept_events": 1}},
    {"fact_verification": {"degraded_reason": "bad_response_shape"}},
])
@pytest.mark.parametrize("query", ["Where was the appointment?", "查一下预约地点", "Appointment"])
def test_hits_without_a_completed_review_cannot_certify_or_hide_a_record(trace, query):
    events = originals("Piano appointment at Beach Court.")
    answer = project_historical_recall(
        payload=RetrievalPayload(l1_events=events, trace=trace),
        request=RetrievalQuery(query=query, for_finding_projection=True),
    )
    assert answer.insufficient_evidence and answer.fact_limit == FactLimit.UNREVIEWED
    assert answer.findings[0]["statement"] == events[0]["content"]
    assert "vector_relevance" not in str(answer)
    assert not answer.answering_hints.get("prefer_direct_findings")


@pytest.mark.parametrize("change", [
    {"statement": "Piano appointment."}, {"truncated": True}, {"memory_ref": "different"},
    {"correction_status": "later_corrected"}, {"status": "conflicted"},
])
def test_a_changed_or_unavailable_finding_loses_its_review(change):
    events = originals("Piano appointment at Beach Court.")
    finding = {**page(events)[0], **change}
    result = assess(events, reviewed(events, (1, "Beach Court")), [finding])
    assert result.limit == FactLimit.ATTRIBUTE and not result.facts
    assert not {"quote", "value", "vector_rank"}.intersection(finding)


def test_a_page_cannot_borrow_a_review_or_promote_a_literal_by_format():
    events = originals("Workshop room 70.", "The workshop fee was $70.")
    findings = page(events)
    assert assess(events, {}, findings).limit == FactLimit.UNREVIEWED
    assert findings == page(events)
    trace = reviewed(events, (2, "$70"))
    assert not assess(events, trace, findings).limit
    assert [item["memory_ref"] for item in findings] == ["1", "0"]
    assert [item["_rank"] for item in findings] == [0, 1]
    assert assess(events, trace, findings[1:]).limit == FactLimit.ATTRIBUTE


def test_subject_proof_cannot_be_borrowed_by_another_finding_on_same_page():
    events = originals("Nora saw the wallet.", "The wallet was on the desk.")
    trace = reviewed(events, (2, "desk"))
    trace["named_fact_subject_event_ids"] = ["0"]
    assert assess(events, trace, page(events)).limit == FactLimit.ATTRIBUTE
    trace["named_fact_subject_event_ids"] = ["1"]
    assert not assess(events, trace, page(events)).limit


def test_two_reviewed_details_require_both_records_on_the_actual_page():
    events = originals("Piano appointment at White Hall.", "Violin appointment on Monday.")
    trace = reviewed(events, (1, "White Hall"), (2, "Monday"))
    findings = page(events)
    assert not assess(events, trace, findings).limit
    for item in findings:
        partial = assess(events, trace, [item])
        assert partial.limit == FactLimit.CONDITIONAL
        assert [f["memory_ref"] for f in partial.facts] == [item["memory_ref"]]


def test_live_replacement_does_not_inherit_a_stored_review():
    events = originals("My hat is in the car.")
    trace = reviewed(events, (1, "car"))
    assert assess(events, trace, [{**page(events)[0], "kind": "source_record"}]) is None
    events[0]["correction_status"] = "later_corrected"
    assert assess(events, trace, page(events)).limit == FactLimit.ATTRIBUTE


@pytest.mark.parametrize("operation", ["enumerate", "count", "latest_observation", "aggregate"])
def test_specialized_operations_keep_their_own_evidence_contract(operation):
    events = originals("The ticket number was 7.")
    assert assess(events, {"recall_shape": {"operation": operation}}, page(events)) is None
