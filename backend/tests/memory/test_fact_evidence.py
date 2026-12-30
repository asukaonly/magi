"""Exercise evidence assessment both before retrieval packing and on the final release."""

from __future__ import annotations

import pytest

from magi.memory.answer_support import requested_fact, fact_limit
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from magi.memory.retrieval_projection import project_historical_recall


def original(text: str, *, key: str = "id", rank: int = 1) -> dict:
    return {
        "evidence_class": "external_observation", "event_id": key, "content": text, "timestamp": 100,
        "retrieval_trace": {"vector_rank": rank, "vector_relevance": 0.11},
    }


@pytest.mark.parametrize(("question", "statement", "expected"), [
    ("Where was the piano appointment?", "Piano appointment at Beach Court.", "direct"),
    ("Where was the piano appointment?", "Piano appointment at noon.", "contextual"),
    ("Where was the piano appointment?", "I photographed a piano at the store.", "contextual"),
    ("Where was the piano appointment?", "Piano appointment. The race was at Beach Court.", "contextual"),
    ("Where was the piano appointment?", "The dentist appointment was at Beach Court.", "conditional"),
    ("Where was the piano appointment?", "Piano appointment cancelled at Beach Court.", "contextual"),
    ("Where did I attend the robotics course?", "Robotics course scheduled at Park Hall.", "contextual"),
    ("Where did I attend the robotics course?", "I attended the robotics course at Park Hall.", "direct"),
    ("我的签证什么时候到期？", "签证已办好，护照明年三月到期。", "contextual"),
    ("我的签证什么时候到期？", "签证明年三月到期。", "direct"),
    ("怎么识别这批石头？", "夜间拍到一批石头。", "contextual"),
    ("怎么识别这批石头？", "鉴别矿物可以观察光泽。", "conditional"),
    ("Under which road is the subway?", "The subway is above Old Street.", "contextual"),
    ("Under which road is the subway?", "The train runs beneath Old Street.", "conditional"),
    ("Where is my bicycle?", "My scooter is in the garage.", "insufficient"),
    ("What is my parking permit number?", "A permit display.", "contextual"),
])
def test_support_reuses_only_same_asserted_event(question: str, statement: str, expected: str) -> None:
    requirement = requested_fact(question, {"grounding_filter": {"applied": True}})
    assert requirement is not None
    assert requirement.assess(original(statement)) == expected


def test_visible_statement_takes_precedence_over_original_and_does_not_emit_private_features() -> None:
    rows = [original("Piano appointment at Beach Court.")]
    findings = [{"kind": "event", "memory_ref": "id", "statement": "Piano appointment."}]
    result = fact_limit("Where was the piano appointment?", {}, findings, events=rows)
    assert result == "unconfirmed_fact_attribute"
    assert set(findings[0]) == {"kind", "memory_ref", "statement"}


def test_semantic_only_support_is_returned_with_qualified_answer_and_no_rank_leakage() -> None:
    event = original("Inspect the mineral by holding it under sunlight.")
    answer = project_historical_recall(
        payload=RetrievalPayload(l1_events=[event]),
        request=RetrievalQuery(query="How can I identify these rocks?"),
    )
    assert answer.insufficient_evidence
    assert answer.fact_limit == "conditional_fact_support"
    assert answer.answering_hints["prefer_direct_findings"] is False
    assert answer.findings[0]["statement"] == event["content"]
    assert "vector_relevance" not in str(answer)


def test_no_weak_word_reranking_or_borrowing_a_typed_answer_from_another_page() -> None:
    first = {"kind": "event", "statement": "The nursery is in Green Park.", "memory_ref": "a", "_rank": 0}
    second = {"kind": "event", "statement": "New plant seeds.", "memory_ref": "b", "_rank": 1}
    findings = [first, second]
    assert fact_limit("What plant seeds?", {}, findings, events=[], order=True) == "unreviewed_fact"
    assert findings == [first, second]
    direct = {"kind": "event", "statement": "Piano appointment at Beach Court.", "memory_ref": "c", "_rank": 2}
    findings.append(direct)
    query = "Where was the piano appointment?"
    assert fact_limit(query, {}, findings, events=[], order=True) is None
    assert findings == [direct, first, second]
    assert fact_limit(query, {}, findings[1:], events=[]) is not None


def test_a_matching_literal_can_rank_first_without_certifying_an_answer():
    query = "What was the workshop fee?"
    noise = {"kind": "event", "statement": "The workshop was in room 70.", "memory_ref": "a", "_rank": 0}
    price = {"kind": "event", "statement": "The workshop fee was $70.", "memory_ref": "b", "_rank": 1}
    findings = [noise, price]
    assert fact_limit(query, {}, findings, events=[], order=True) == "unreviewed_fact"
    assert [row["memory_ref"] for row in findings] == ["b", "a"]
    assert [row["_rank"] for row in findings] == [0, 1]
    assert fact_limit(query, {}, findings[1:], events=[]) == "unconfirmed_fact_attribute"


@pytest.mark.parametrize("operation", ["count", "latest_observation"])
def test_specialized_operations_are_not_reinterpreted_as_general_fact_questions(operation: str) -> None:
    assert requested_fact("What was the bus number?", {"recall_shape": {"operation": operation}}) is None


def test_grounded_candidate_and_required_relation_must_agree() -> None:
    event = original("A cable car passes beneath Alder Hill.")
    query = "Under which landmark did the gondola pass?"
    trace = {"grounding_filter": {"applied": True, "input_events": 7, "kept_events": 1}}
    finding = {"kind": "event", "statement": event["content"], "memory_ref": "id"}
    assert fact_limit(query, trace, [finding], events=[event]) == "conditional_fact_support"
    trace["grounding_filter"]["support_spans"] = {"id": [0, len(event["content"])]}
    assert fact_limit(query, trace, [finding], events=[event]) is None
    other = {**finding, "statement": "A cable car stops at Alder Hill."}
    assert fact_limit(query, trace, [other], events=[event]) is not None
    # A record merged later from a live source was never checked by this grounding pass.
    live = {**finding, "kind": "source_record", "memory_ref": "source:other"}
    assert fact_limit(query, trace, [live], events=[event]) is not None


def test_subject_proof_cannot_be_borrowed_by_another_finding_on_same_page() -> None:
    rows = [
        {"kind": "event", "statement": "Nora saw the wallet.", "memory_ref": "n"},
        {"kind": "event", "statement": "The wallet was on the desk.", "memory_ref": "m"},
    ]
    result = fact_limit(
        "Where was my wallet?", {"named_fact_subject_event_ids": ["n"]}, rows, events=[],
    )
    assert result == "unconfirmed_fact_attribute"


def test_unrelated_summary_does_not_supply_missing_detail() -> None:
    answers = [
        {"kind": "event", "statement": "Piano appointment.", "memory_ref": "c"},
        {"kind": "reflection", "statement": "A picnic at Beach Court.", "memory_ref": "b"},
    ]
    assert fact_limit("Where was the piano appointment?", {}, answers, events=[]) is not None


@pytest.mark.parametrize(("question", "irrelevant", "answer"), [
    ("我的护照号码是什么？", "我的护照号码已更改。", "我的护照号码是E1234567。"),
    ('What is the color of "Cloud"?', "Cloud was a film.", "Cloud is blue."),
    ("What is my parcel code?", "My parcel code was updated in 2022.", "My parcel code is Q-314."),
])
def test_attribute_requires_an_asserted_value(question, irrelevant, answer):
    check = requested_fact(question, {})
    assert check is not None
    assert check.assess(original(irrelevant)) != "direct"
    assert check.assess(original(answer)) == "direct"


def test_distinct_question_parts_both_need_evidence_on_visible_page():
    query = "Where was the piano appointment and when was the violin appointment?"
    answers = [
        {"kind": "event", "statement": "Piano appointment at White Hall.", "memory_ref": "a"},
        {"kind": "event", "statement": "Violin appointment on Monday.", "memory_ref": "b"},
    ]
    assert fact_limit(query, {}, answers[:1], events=[]) is not None
    assert fact_limit(query, {}, answers[1:], events=[]) is not None
    assert fact_limit(query, {}, answers, events=[]) is None


def test_later_corrected_original_cannot_confirm_current_subject():
    query = "Where is my hat?"
    source = {**original("My hat is in the car."), "correction_status": "later_corrected"}
    findings = [{"kind": "event", "statement": source["content"], "memory_ref": "id"}]
    assert fact_limit(query, {}, findings, events=[source]) is not None


@pytest.mark.parametrize(("query", "statement"), [
    ('Who edited "Ocean Almanac"?', "Ocean Almanac was printed in April."),
    ("What was the station service manager's email?", "The station service manager arrived early."),
    ("What color was the rental truck?", "The courier van was red."),
])
def test_verbatim_quote_does_not_replace_the_requested_property_or_identity(query, statement):
    event = original(statement)
    trace = {"fact_verification": {"support_spans": {"id": [0, len(statement)]}}}
    findings = [{"kind": "event", "statement": statement, "memory_ref": "id"}]
    assert fact_limit(query, trace, findings, events=[event]) == "conditional_fact_support"


@pytest.mark.parametrize(("reading", "valid"), [
    ("Old wharf air temperature was -1.2 degrees.", True),
    ("Old wharf water temperature was 12 degrees.", False),
    ("Old wharf air temperature sensor needs servicing.", False),
    ("Old wharf air temperature unknown. Water temperature was 24.", False),
    ("Old wharf air temperature log 2026-12-05.", False),
])
def test_published_alias_still_requires_the_requested_reading(reading, valid):
    answer = {"kind": "event", "memory_ref": "a", "statement": reading}
    reason = fact_limit(
        "What was the latest air temperature recorded at River Point?",
        {"named_fact_subject_event_ids": ["a"]}, [answer], events=[],
    )
    assert (reason is None) is valid


def test_a_place_cannot_supply_a_price_without_a_verifier():
    question = "我那次宠物美容预约花了多少钱？"
    event = original("日程里有一项宠物美容预约，地点为云杉小屋。")
    finding = {"kind": "event", "memory_ref": "id", "statement": event["content"]}
    assert fact_limit(question, {}, [finding], events=[event]) == "unconfirmed_fact_attribute"
