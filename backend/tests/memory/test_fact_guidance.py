"""Product fact verification, page scope and answer strategy."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.answer_support import fact_limit
from magi.memory.fact_guidance import bind_details, assess_fact_page, review_question
from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery


def _events(*texts):
    return [{"event_id": f"record-{i}", "source": "notes", "content": text} for i, text in enumerate(texts)]


def _page(events):
    return [{"kind": "event", "statement": e["content"], "memory_ref": e["event_id"]} for e in events]


def _claim(value, index=1, relation="direct"):
    return {"idx": index, "value": value, "relation": relation}


def _review(events, *claims, complete=True):
    data = bind_details({"support": list(claims), "complete": complete}, events, content_cap=4000)
    return {"fact_verification": data}


@pytest.mark.asyncio
async def test_verification_uses_original_question_and_keeps_untouched_candidates():
    events = _events("A cycling itinerary.", "The potter recommended grog for crack prevention.")
    query = "What did the ceramics teacher suggest adding to the clay so my bowls wouldn't split?"
    request = RetrievalQuery(query="potter", exclude_user_text=query, for_finding_projection=True)
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
        "complete": True, "support": [_claim("grog", 2)],
    })))
    result = await GroundingFilter(llm_bridge=bridge, min_candidates=16).apply(
        RetrievalPayload(l1_events=events), request,
    )
    prompt = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert prompt["query"] == query and request.query == "potter"
    assert "grog" not in str(result.trace)
    findings = _page(events)
    assert fact_limit(query, result.trace, findings, events=events, order=True) is None
    assert findings[0]["memory_ref"] == "record-1"
    assert result.l1_events[0]["event_id"] == "record-0"
    assert assess_fact_page(query, result.trace, findings[:1], events=events).strategy == "answer"
    assert assess_fact_page(query, result.trace, findings[1:], events=events).strategy == "abstain"


@pytest.mark.parametrize("operation", ["count", "enumerate", "aggregate", "latest_observation", "existence"])
def test_non_search_operations_are_outside_semantic_review(operation):
    request = RetrievalQuery(query="What was listed?", for_finding_projection=True)
    assert review_question(request, {"recall_shape": {"operation": operation}}) is None
    assert review_question(request, {"recall_shape": {"freshness": "current"}}) is None
    assert review_question(request, {"recall_shape": {"desired_coverage": "exhaustive"}}) is None
    request.include_conversation = True
    assert review_question(request, {}) is None


def test_each_detail_must_still_be_visible_after_paging():
    events = _events("Bring linen to the lesson.", "Workshop room: 3B.")
    question = "What material did we need and which room was booked?"
    trace = _review(events, _claim("linen"), _claim("3B", 2))
    page = _page(events)
    assert assess_fact_page(question, trace, page, events=events).strategy == "answer"
    assert fact_limit(question, trace, page, events=events) is None
    for subset in (page[:1], page[1:], [page[0], dict(page[1], statement="Workshop room")]):
        guidance = assess_fact_page(question, trace, subset, events=events)
        assert guidance.strategy == "qualify"
        assert len(guidance.facts) == 1 and guidance.missing == ["other_requested_detail"]
        assert fact_limit(question, trace, subset, events=events)
    for invalid in (_claim("linen"), _claim("no such room", 2), _claim("3B", True)):
        trace = _review(events, _claim("linen"), invalid)
        assert assess_fact_page(question, trace, page, events=events).strategy == "qualify"


@pytest.mark.parametrize(("question", "text", "value", "limit"), [
    ("What did I actually buy?", "I planned to get a scanner.", "scanner", "outcome_unconfirmed"),
    ("我实际去了哪里？", "预约地点是南门。", "南门", "outcome_unconfirmed"),
    ("What was my suitcase color?", "A green ticket is inside.", "green", "identity_uncertain"),
    ("What was my suitcase color?", "My suitcase is green.", "suitcase", "detail_missing"),
    ("Which hotel did I stay at?", "I never stayed at the Pine.", "Pine", "detail_missing"),
    ("What was under the table?", "The cork was not under it.", "cork", "detail_missing"),
    ("Who wrote 《Spring》?", "Mara wrote Summer.", "Mara", "identity_uncertain"),
    ("Where is my diary?", "His diary is inside the safe.", "safe", "detail_missing"),
])
def test_model_cannot_promote_a_known_mismatch(question, text, value, limit):
    events = _events(text)
    trace = _review(events, _claim(value))
    result = assess_fact_page(question, trace, _page(events), events=events)
    assert result.strategy == "qualify" and result.missing == [limit]
    assert result.facts[0]["quote"] == text


def test_no_evidence_from_changed_or_unidentifiable_original():
    question = "What was the name of the lake?"
    events = _events("The trail leads to Fern Lake.")
    trace = _review(events, _claim("Fern Lake"))
    page = _page(events)
    for extra in ({"status": "conflicted"}, {"truncated": True}, {"correction_status": "later_corrected"}):
        assert assess_fact_page(question, trace, [dict(page[0], **extra)], events=events).strategy == "abstain"
    trace["named_fact_subject_event_ids"] = []
    assert assess_fact_page(question, trace, page, events=events).strategy == "abstain"
    for value, text in [("Lake", "Lake one. Lake two."), ("Hill", "Fern Lake."), ("Lake", "x"*4100+"Lake")]:
        events = _events(text)
        trace = _review(events, _claim(value))
        assert trace["fact_verification"] == {"details": [], "complete": False}


@pytest.mark.parametrize("complete", [True, False])
def test_different_originals_can_corroborate_the_same_literal(complete):
    events = _events("My jacket was red.", "The photo shows that my jacket was red.")
    trace = _review(events, _claim("red"), _claim("red", 2), complete=complete)
    question = "What color was my jacket?"
    result = assess_fact_page(question, trace, _page(events), events=events)
    assert result.strategy == ("answer" if complete else "qualify")
    assert result.missing == ([] if complete else ["other_requested_detail"])
    assert [fact["value"] for fact in result.facts] == ["red", "red"]
    assert [fact["memory_ref"] for fact in result.facts] == ["record-0", "record-1"]


def test_conflicting_specific_values_require_clarification():
    events = _events("My jacket was red.", "My jacket was blue.")
    trace = _review(events, _claim("red"), _claim("blue", 2))
    result = assess_fact_page("What color was my jacket?", trace, _page(events), events=events)
    assert result.strategy == "clarify"
    assert result.missing == ["conflicting_records"]
    assert all(f["support"] != "direct" for f in result.facts)


@pytest.mark.parametrize("relations", [("direct", "direct"), ("direct", "ambiguous"), ("ambiguous", "ambiguous")])
def test_competing_values_require_two_bound_originals_for_one_detail(relations):
    events = _events("My jacket was red.", "My jacket was blue.")
    question = "What color was my jacket?"
    trace = _review(events, _claim("red", relation=relations[0]), _claim("blue", 2, relation=relations[1]))
    page = _page(events)
    assert fact_limit(question, trace, page, events=events) == "conflicting_fact_values"
    assert fact_limit(question, trace, page[:1], events=events) != "conflicting_fact_values"
    assert fact_limit(
        question, trace, [page[0], dict(page[1], truncated=True)], events=events,
    ) != "conflicting_fact_values"


def test_competing_values_do_not_swallow_independent_answers_or_identical_literals():
    events = _events("My jacket was red.", "My bag was blue.")
    trace = _review(events, _claim("red"), _claim("blue", 2, relation="ambiguous"))
    question = "What color was my jacket and what color was my bag?"
    assert fact_limit(question, trace, _page(events), events=events) == "conditional_fact_support"
    events = _events("My jacket was red.", "The other jacket was red.")
    trace = _review(events, _claim("red"), _claim("red", 2, relation="ambiguous"))
    assert fact_limit(
        "What color was my jacket?", trace, _page(events), events=events,
    ) == "conditional_fact_support"


@pytest.mark.parametrize("claim", [None, {}, _claim(3), _claim("yes", relation=[]), _claim("yes", 0)])
def test_malformed_review_cannot_unlock_a_direct_answer(claim):
    events = _events("yes")
    trace = _review(events, claim)
    result = assess_fact_page("What did I say?", trace, _page(events), events=events)
    assert result.strategy == "abstain" and result.facts == []

def test_two_values_from_one_sentence_do_not_complete_two_independent_questions():
    events = _events("Bring linen and silk to the lesson.")
    trace = _review(events, _claim("linen"), _claim("silk"))
    guidance = assess_fact_page("What material did we need and which room was booked?", trace, _page(events), events=events)
    assert guidance.strategy == "qualify"
    assert guidance.missing == ["other_requested_detail"]


def test_direct_literal_preserves_source_units_and_original_sentence():
    events = _events("The note raised the cap from 24 to 72 hours.")
    trace = _review(events, _claim("72 hours"))
    fact = assess_fact_page("How long was the new cap?", trace, _page(events), events=events).facts[0]
    assert fact["value"] == "72 hours"
    assert fact["quote"] == events[0]["content"]
    assert "72 hours" not in json.dumps(trace)


def test_multiple_literals_in_one_sentence_do_not_privilege_one_value():
    events = _events("The swatches were green and gold.")
    trace = _review(events, _claim("green"), _claim("gold"))
    guidance = assess_fact_page("What colors were the swatches?", trace, _page(events), events=events)
    assert len(guidance.facts) == 1 and "value" not in guidance.facts[0]


@pytest.mark.parametrize(("question", "text", "selected"), [
    ("我那次宠物美容预约花了多少钱？", "日程里有一项宠物美容预约，地点为云杉小屋。", "云杉小屋"),
    ("How much did I pay?", "I was assigned seat 53.", "53"),
    ("What was the invoice amount?", "Invoice 48 was for $95.", "48"),
    ("维修单价是多少？", "维修单价是98元，工单号是8612。", "8612"),
    ("What date was confirmed?", "The confirmation for May 2 named Hill Lane.", "Hill Lane"),
    ("我的订单编号是什么？", "我的订单编号是A42，B81已失效。", "B81"),
    ("What was the parcel code?", "The parcel code is AA-1234.", "1234"),
    ("What was the contact email address?", "The contact is Elin at the office.", "Elin"),
    ("小周的邮箱地址是什么？", "小周的邮箱地址是 north@example.test。", "example.test"),
])
def test_a_literal_with_the_wrong_type_is_never_direct(question, text, selected):
    events = _events(text)
    guidance = assess_fact_page(question, _review(events, _claim(selected)), _page(events), events=events)
    assert guidance.strategy in {"qualify", "abstain"}
    assert all(fact["support"] != "direct" and "value" not in fact for fact in guidance.facts)


@pytest.mark.parametrize(("question", "text", "selected"), [
    ("我那次宠物美容预约花了多少钱？", "宠物美容预约花了168元。", "168元"),
    ("How much did I pay?", "I paid $85.50.", "$85.50"),
    ("What was the invoice amount?", "The invoice amount was USD 1,250.", "USD 1,250"),
    ("What is the email address of Orchid?", "Orchid uses orchid@example.test.", "orchid@example.test"),
    ("What was the contact email address?", "Contact email address: north-2@example.test.", "north-2@example.test"),
    ("What date was confirmed?", "It was confirmed on May 2.", "May 2"),
    ("我的订单编号是什么？", "我的订单编号是A42。", "A42"),
    ("What was the parcel code?", "The parcel code is AA-1234.", "AA-1234"),
])
def test_a_checked_value_keeps_its_units_and_identifier(question, text, selected):
    events = _events(text)
    guidance = assess_fact_page(question, _review(events, _claim(selected)), _page(events), events=events)
    assert guidance.strategy == "answer"
    assert guidance.facts[0]["value"] == selected


@pytest.mark.parametrize(("question", "text", "selected"), [
    ('What is the email address of "Orchid"?', "Try orchid@example.test.", "orchid@example.test"),
    ("What is the email address of Orchid?", "Try orchid@example.test.", "orchid@example.test"),
    ('What color is "Blue"?', "The boat is blue.", "blue"),
])
def test_the_selected_literal_cannot_also_be_the_only_mention_of_its_owner(question, text, selected):
    events = _events(text)
    result = assess_fact_page(question, _review(events, _claim(selected)), _page(events), events=events)
    assert result.strategy != "answer"
    assert all("value" not in fact for fact in result.facts)


def test_a_literal_must_identify_one_occurrence_inside_the_selected_sentence():
    events = _events("Lane 30 was closed for 30 minutes.")
    assert _review(events, _claim("30"))["fact_verification"] == {"details": [], "complete": False}
