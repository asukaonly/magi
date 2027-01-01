"""Product fact verification, page scope and answer strategy."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.memory.fact_guidance import bind_details, assess_fact_page, review_question
from magi.memory.hybrid_retrieval.grounding_filter import GroundingFilter
from magi.memory.hybrid_retrieval.models import RetrievalPayload, RetrievalQuery


def _events(*texts):
    return [{"event_id": f"record-{i}", "source": "notes", "content": text} for i, text in enumerate(texts)]


def _page(events):
    return [{"kind": "event", "statement": e["content"], "memory_ref": e["event_id"]} for e in events]


def _claim(value, index=1, relation="direct", *, slot=1, kind="text"):
    return {"idx": index, "value": value, "relation": relation, "slot": slot, "format": kind}


def _review(events, *claims, complete=True):
    data = bind_details({"support": list(claims), "complete": complete, "usable": True}, events, content_cap=4000)
    return {"fact_verification": data}


@pytest.mark.asyncio
async def test_verification_uses_original_question_and_keeps_untouched_candidates():
    events = _events("A cycling itinerary.", "The potter recommended grog for crack prevention.")
    query = "What did the ceramics teacher suggest adding to the clay so my bowls wouldn't split?"
    request = RetrievalQuery(query="potter", exclude_user_text=query, for_finding_projection=True)
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
        "complete": True, "usable": False, "support": [_claim("grog", 2)],
    })))
    result = await GroundingFilter(llm_bridge=bridge, min_candidates=16).apply(
        RetrievalPayload(l1_events=events), request,
    )
    prompt = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert prompt["query"] == query and request.query == "potter"
    assert "grog" not in str(result.trace)
    findings = _page(events)
    assert assess_fact_page(result.trace, findings, events=events, order=True).limit is None
    assert findings[0]["memory_ref"] == "record-1"
    assert result.l1_events[0]["event_id"] == "record-0"
    assert assess_fact_page(result.trace, findings[:1], events=events).strategy == "answer"
    assert assess_fact_page(result.trace, findings[1:], events=events).strategy == "abstain"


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
    trace = _review(events, _claim("linen"), _claim("3B", 2, slot=2))
    page = _page(events)
    assert assess_fact_page(trace, page, events=events).strategy == "answer"
    for subset in (page[:1], page[1:], [page[0], dict(page[1], statement="Workshop room")]):
        guidance = assess_fact_page(trace, subset, events=events)
        assert guidance.strategy == "qualify"
        assert len(guidance.facts) == 1 and guidance.missing == ["other_requested_detail"]
        assert guidance.limit
    for invalid in (_claim("linen"), _claim("no such room", 2), _claim("3B", True)):
        trace = _review(events, _claim("linen"), invalid)
        assert assess_fact_page(trace, page, events=events).strategy == "qualify"


@pytest.mark.parametrize(("relation", "limit"), [
    ("plan", "outcome_unconfirmed"), ("possible", "identity_uncertain"), ("context", "detail_missing"),
])
def test_model_limit_is_preserved_with_the_whole_sentence(relation, limit):
    events = _events("We never went to Park Hall.")
    trace = _review(events, _claim("Park Hall", relation=relation))
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "qualify" and result.missing == [limit]
    assert result.facts[0]["quote"] == events[0]["content"]
    assert not result.usable and "value" not in result.facts[0]


def test_no_evidence_from_changed_or_unidentifiable_original():
    events = _events("The trail leads to Fern Lake.")
    trace = _review(events, _claim("Fern Lake"))
    page = _page(events)
    for extra in ({"status": "conflicted"}, {"truncated": True}, {"correction_status": "later_corrected"}):
        assert assess_fact_page(trace, [dict(page[0], **extra)], events=events).strategy == "abstain"
    trace["named_fact_subject_event_ids"] = []
    assert assess_fact_page(trace, page, events=events).strategy == "abstain"
    for value, text in [("Lake", "Lake one. Lake two."), ("Hill", "Fern Lake."), ("Lake", "x"*4100+"Lake")]:
        events = _events(text)
        trace = _review(events, _claim(value))
        assert trace["fact_verification"] == {"details": [], "complete": False, "usable": False}


@pytest.mark.parametrize("complete", [True, False])
def test_different_originals_can_corroborate_the_same_literal(complete):
    events = _events("My jacket was red.", "The photo shows that my jacket was red.")
    trace = _review(events, _claim("red"), _claim("red", 2), complete=complete)
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == ("answer" if complete else "qualify")
    assert result.missing == ([] if complete else ["other_requested_detail"])
    assert [fact["value"] for fact in result.facts] == ["red", "red"]
    assert [fact["memory_ref"] for fact in result.facts] == ["record-0", "record-1"]


def test_conflicting_specific_values_require_clarification():
    events = _events("My jacket was red.", "My jacket was blue.")
    trace = _review(events, _claim("red"), _claim("blue", 2))
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "clarify"
    assert result.missing == ["conflicting_records"]
    assert all(f["support"] != "direct" for f in result.facts)


@pytest.mark.parametrize("relations", [("direct", "direct"), ("direct", "ambiguous"), ("ambiguous", "ambiguous")])
def test_competing_values_require_two_bound_originals_for_one_detail(relations):
    events = _events("My jacket was red.", "My jacket was blue.")
    trace = _review(events, _claim("red", relation=relations[0]), _claim("blue", 2, relation=relations[1]))
    page = _page(events)
    assert assess_fact_page(trace, page, events=events).limit == "conflicting_fact_values"
    assert assess_fact_page(trace, page[:1], events=events).limit != "conflicting_fact_values"
    assert assess_fact_page(
        trace, [page[0], dict(page[1], truncated=True)], events=events,
    ).limit != "conflicting_fact_values"


def test_competing_values_do_not_swallow_independent_answers_or_identical_literals():
    events = _events("My jacket was red.", "My bag was blue.")
    trace = _review(events, _claim("red"), _claim("blue", 2, relation="ambiguous", slot=2))
    assert assess_fact_page(trace, _page(events), events=events).limit == "conditional_fact_support"
    events = _events("My jacket was red.", "The other jacket was red.")
    trace = _review(events, _claim("red"), _claim("red", 2, relation="ambiguous"))
    assert assess_fact_page(trace, _page(events), events=events).limit == "conditional_fact_support"


@pytest.mark.parametrize("claim", [None, {}, _claim(3), _claim("yes", relation=[]), _claim("yes", 0)])
def test_malformed_review_cannot_unlock_a_direct_answer(claim):
    events = _events("yes")
    trace = _review(events, claim)
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "abstain" and result.facts == []

def test_distinct_slots_can_share_a_quote_without_claiming_a_unique_action_value():
    events = _events("Bring linen and silk to the lesson.")
    trace = _review(events, _claim("linen"), _claim("silk", slot=2))
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "answer"
    assert [fact["value"] for fact in result.facts] == ["linen", "silk"]
    assert not result.usable


def test_direct_literal_preserves_source_units_and_original_sentence():
    events = _events("The note raised the cap from 24 to 72 hours.")
    trace = _review(events, _claim("72 hours"))
    fact = assess_fact_page(trace, _page(events), events=events).facts[0]
    assert fact["value"] == "72 hours"
    assert fact["quote"] == events[0]["content"]
    assert "72 hours" not in json.dumps(trace)


def test_two_values_for_one_slot_in_one_sentence_are_not_independent_witnesses():
    events = _events("The swatches were green and gold.")
    trace = _review(events, _claim("green"), _claim("gold"))
    guidance = assess_fact_page(trace, _page(events), events=events)
    assert guidance.strategy == "clarify" and guidance.limit == "conditional_fact_support"
    assert all("value" not in f for f in guidance.facts)


@pytest.mark.parametrize(("text", "selected", "kind"), [
    ("I was assigned seat 53.", "53", "money"),
    ("Invoice 48 was for $95.", "48", "money"),
    ("维修单价是98元，工单号是8612。", "8612", "money"),
    ("The confirmation for May 2 named Hill Lane.", "Hill Lane", "time"),
    ("The parcel code is AA-1234.", "1234", "identifier"),
    ("The reference is Z-197.", "Z-19", "text"),
    ("The reference is Z-197.", "197", "text"),
    ("The contact is Elin at the office.", "Elin", "email"),
    ("小周的邮箱地址是 north@example.test。", "example.test", "email"),
    ("I paid 158.90 EUR.", "8.90 EUR", "money"),
    ("I paid 158.90 EUR.", "158.90", "text"),
    ("The price is $12.", "12", "identifier"),
    ("Meet at 12:30.", "30", "text"),
    ("Write to a+b@home.test.", "b@home.test", "email"),
    ("Lane 30 was closed for 30 minutes.", "30", "text"),
])
def test_bad_format_duplicate_and_partial_tokens_do_not_bind(text, selected, kind):
    events = _events(text)
    trace = _review(events, _claim(selected, kind=kind))
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "abstain" and not result.facts


@pytest.mark.parametrize(("text", "selected", "kind"), [
    ("宠物美容预约花了168元。", "168元", "money"),
    ("I paid $85.50.", "$85.50", "money"),
    ("The invoice amount was USD 1,250.", "USD 1,250", "money"),
    ("Orchid uses orchid@example.test.", "orchid@example.test", "email"),
    ("Contact email address: north-2@example.test.", "north-2@example.test", "email"),
    ("It was confirmed on May 2.", "May 2", "text"),
    ("我的订单编号是A42。", "A42", "identifier"),
    ("The parcel code is AA-1234.", "AA-1234", "identifier"),
])
def test_a_checked_value_keeps_its_units_and_identifier(text, selected, kind):
    events = _events(text)
    trace = _review(events, _claim(selected, kind=kind))
    guidance = assess_fact_page(trace, _page(events), events=events)
    assert guidance.strategy == "answer"
    assert guidance.facts[0]["value"] == selected


def test_binding_loses_authority_if_original_changes_around_the_same_quote():
    events = _events("My code is Z-19.")
    trace = _review(events, _claim("Z-19"))
    assert assess_fact_page(trace, _page(events), events=events).usable
    events[0]["content"] += " Discard it."
    result = assess_fact_page(trace, _page(events), events=events)
    assert not result.usable and result.strategy == "abstain"


@pytest.mark.parametrize("change", [
    {"complete": 1}, {"usable": "yes"}, {"usable": None}, {"support": "yes"},
])
def test_invalid_structure_cannot_establish_a_review(change):
    events = _events("A confirmed value.")
    raw = {"support": [_claim("value")], "complete": True, "usable": True, **change}
    assert not bind_details(raw, events, content_cap=4000)


@pytest.mark.parametrize("slot", [None, 0, -1, True, 2, 88])
def test_empty_invalid_or_missing_first_slot_never_completes_a_review(slot):
    events = _events("A confirmed value.")
    trace = _review(events, _claim("value", slot=slot))
    assert not trace["fact_verification"]["complete"] and not trace["fact_verification"]["usable"]


@pytest.mark.asyncio
async def test_verifier_uses_the_owner_task_including_an_imperative_and_original_authorship():
    request = RetrievalQuery(query="波止場", exclude_user_text="番号を原文のまま保存して。", for_finding_projection=True)
    events = _events("予定は明日。番号は Z-19 です。", "The number is P-3.")
    events[0].update(author_type="user", source="chat")
    events[1].update(author_type="assistant", source="chat")
    response = {"complete": True, "usable": True, "support": [_claim("Z-19", kind="identifier")]}
    bridge = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(response)))
    result = await GroundingFilter(llm_bridge=bridge, min_candidates=16).apply(RetrievalPayload(l1_events=events), request)
    prompt = json.loads(bridge.chat.await_args.kwargs["messages"][0]["content"])
    assert prompt["query"] == request.exclude_user_text
    assert [c["author"] for c in prompt["candidates"]] == ["user", "assistant"]
    assert result.trace["fact_verification"]["usable"]
    assert "Z-19" not in str(result.trace)


@pytest.mark.parametrize(("text", "linked", "supported"), [
    ("Contact orchid@example.test.", False, False),
    ("Contact orchid@example.test.", True, True),
    ("Orchid is reachable at orchid@example.test.", False, True),
    ("Ask Orchid about registration. Contact orchid@example.test.", False, True),
    ("The Orchids' contact is orchid@example.test.", False, False),
])
def test_named_subject_cannot_come_only_from_the_selected_value(text, linked, supported):
    from magi.memory.hybrid_retrieval.grounding import subject_event_ids

    events = _events(text)
    trace = _review(events, _claim("orchid@example.test", kind="email"))
    if linked:
        trace["linked_subject_event_ids"] = ["record-0"]
    trace["named_fact_subject_event_ids"] = subject_event_ids("Orchid", events, trace)
    assessment = assess_fact_page(trace, _page(events), events=events)
    assert assessment.usable is supported
    assert (assessment.strategy == "answer") is supported


@pytest.mark.parametrize(("text", "value"), [
    ("123", "123"), ("“北门”。", "北门"), ("copper!", "copper"), ("old@example.test", "old@example.test"),
])
def test_unsupported_standalone_value_cannot_verify_a_property_or_authorize_reuse(text, value):
    events = _events(text)
    trace = _review(events, _claim(value))
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "abstain" and not result.facts and not result.usable


@pytest.mark.parametrize(("text", "value"), [
    ("编号：123", "123"), ("门？北门。", "北门"), ("colour=copper", "copper"), ("連絡先 old@example.test", "old@example.test"),
])
def test_terse_originals_can_ground_a_reviewed_property(text, value):
    events = _events(text)
    trace = _review(events, _claim(value))
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.strategy == "answer" and result.facts[0]["value"] == value and result.usable


def test_a_whole_statement_can_explain_why_the_value_is_unknown():
    events = _events("我的护照号码已更改。")
    trace = _review(events, _claim("我的护照号码已更改", relation="context"), complete=False)
    result = assess_fact_page(trace, _page(events), events=events)
    assert result.facts[0]["quote"] == events[0]["content"]
    assert "value" not in result.facts[0] and not result.usable
