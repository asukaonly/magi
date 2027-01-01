"""Request-scoped source ranges must survive grounding and locator creation."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from _shared.memory_events import projected_event
from magi.memory.evidence import classify_event_evidence
from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1FactClaim, L2Phase1Result
from magi.memory.l2.pipeline.claim_grounding import ground_phase1_fact_claims
from magi.memory.l2.pipeline.claim_persistence import _claim_event_links, _evidence_locator
from magi.memory.l2.prompt_evidence_refs import evidence_ref_labels


def _index(*events):
    window = L2EventWindow(events=list(events))
    return ClaimSpanIndex.build(window, evidence_ref_labels(window, [{"event_id": "prior"}]))


def test_text_is_sliced_from_snapshot_without_normalizing_or_splitting_corrections():
    text = "你记错了，我希望你一直叫我小周，不是小舟。"
    event = L2BatchEvent("current", text + " \r\n  My name is Zoë. 今後はユキです！  ")
    index = _index(event)
    assert list(index.by_ref) == ["E1.S1", "E1.S2", "E1.S3"]
    assert [s.text for s in index.by_ref.values()] == [text, "My name is Zoë.", "今後はユキです！"]
    for span in index.by_ref.values():
        assert span.locate(event, span.text) == (span.start, span.end)
        assert event.content[span.start:span.end] == span.text
    assert index.by_ref["E1.S1"].end == len(text)
    assert index.by_ref["E1.S1"].locate(replace(event, content=event.content + "!"), text) is None


def test_user_feedback_requires_the_complete_instruction_even_for_a_replayed_reference():
    event = L2BatchEvent("note", "Keep replies short. Except when I ask for details.", author_type="user", source="chat")
    first = _index(event).by_ref["E1.S1"]
    scoped = replace(event, metadata_json={
        "reply_feedback_scope": "user", "feedback_target_message_id": "reply", "feedback_target_turn_id": "turn",
    })
    assert first.locate(scoped, first.text) is None
    index = _index(scoped)
    assert list(index.by_ref) == ["E1.S1"]
    assert index.by_ref["E1.S1"].locate(scoped, event.content) == (0, len(event.content))


@pytest.mark.parametrize("author,source,kind", [
    ("user", "chat", ""), ("external", "local_documents", "source_event"),
])
def test_citation_scope_omits_structural_material_and_masked_values(author, source, kind):
    content = "> quote\n\n~~~\ncode\n~~~\n\n我是[REDACTED_ID]。我喜欢 DIIV。"
    event = L2BatchEvent("doc", content, author_type=author, source=source, event_type=kind)
    index = _index(
        L2BatchEvent("a", "Assistant.", author_type="assistant"),
        event,
        L2BatchEvent("b", "Other.", author_type="external", source="chat"),
    )
    assert [(s.ref, s.text) for s in index.by_ref.values()] == [("E2.S1", "我喜欢 DIIV。")]
    assert not _index(event, event).by_ref


def test_later_duplicate_keeps_the_selected_occurrence_and_never_rebinds():
    quote = "我喜欢 DIIV。"
    first = L2BatchEvent("first", quote)
    event = L2BatchEvent("last", f"> {quote}\n\n{quote} {quote}")
    span = _index(first, event).by_ref["E2.S2"]
    claim = L2Phase1FactClaim(
        subject_ref="user:self", predicate="LIKES", object_ref="DIIV", object_type="group",
        evidence_text=quote, supporting_event_ids=["last"], evidence_span=span,
    )
    result = L2Phase1Result(fact_claims=[claim])
    assert ground_phase1_fact_claims(result, L2EventWindow(events=[first, event]))["kept"] == 1
    assert claim.supporting_event_ids == ["last"]
    locator = _evidence_locator(event, span)
    assert locator["start"] == event.content.rindex(quote)
    assert locator["end"] == len(event.content)
    assert "evidence_span" not in claim.to_dict()
    assert L2Phase1FactClaim.from_dict({"_evidence_span": {"ref": "E2.S1"}}).evidence_span is None
    assert ground_phase1_fact_claims(result, L2EventWindow(events=[first]))["rejected"] == 1


@pytest.mark.parametrize("change", [
    {"user_id": "other"}, {"session_id": "other"}, {"source": "manual_entry"},
    {"author_type": "external"}, {"content_source": "pinned_payload"},
])
def test_same_text_with_different_provenance_cannot_be_reused(change):
    event = L2BatchEvent("first", "I like jazz.", user_id="u1", session_id="s1", source="chat")
    span = _index(event).by_ref["E1.S1"]
    assert span.locate(replace(event, **change), span.text) is None


@pytest.mark.parametrize("mutation", ["missing", "mismatch", "empty", "extra", "ambiguous", "case", "spacing"])
def test_claim_cannot_recover_evidence_by_text_search(mutation):
    event = L2BatchEvent("first", "I  like jazz.")
    span = _index(event).by_ref["E1.S1"]
    events = [event, replace(event, event_id="copy")]
    if mutation == "ambiguous":
        events.append(replace(event, content="Edited"))
    claim = L2Phase1FactClaim(
        subject_ref="user:self", predicate="LIKES", object_ref="jazz", object_type="topic",
        evidence_text={"case": "i  like jazz.", "spacing": "I like jazz."}.get(mutation, span.text),
        supporting_event_ids={"empty": [], "mismatch": ["copy"], "extra": ["first", "copy"]}.get(mutation, ["first"]),
        evidence_span=None if mutation == "missing" else span,
    )
    result = L2Phase1Result(fact_claims=[claim])
    assert ground_phase1_fact_claims(result, L2EventWindow(events=events)) == {"kept": 0, "rejected": 1}
    assert result.fact_claims == []


def test_claim_writer_rechecks_authority_and_does_not_repair_a_missing_source():
    raw = projected_event(
        event_type="UserMessage", source="chat", author_type="user", content="I like jazz.",
        event_id="owner", user_id="u1", session_id="s1",
    )
    event = L2BatchEvent.from_dict(raw.to_dict())
    span = _index(event).by_ref["E1.S1"]
    claim = L2Phase1FactClaim(
        subject_ref="user:self", predicate="LIKES", object_ref="jazz", object_type="topic",
        evidence_text=span.text, supporting_event_ids=["owner"], evidence_span=span,
    )
    batch = SimpleNamespace(
        event_window=L2EventWindow(events=[event]), stored_event=raw,
        eligible_events=[(raw, classify_event_evidence(raw), None)],
    )
    link, = _claim_event_links(batch, claim, antecedent_events={})
    assert link.event_id == "owner" and link.evidence_locator["content_hash"] == span.content_hash
    assert not _claim_event_links(batch, replace(claim, evidence_span=None), antecedent_events={})
    contextual = replace(claim, evidence_mode="clarification", antecedent_event_ids=["prior"])
    assert not _claim_event_links(batch, contextual, antecedent_events={})
    prior = replace(raw, event_id="prior", content="Which music?")
    assert not _claim_event_links(batch, contextual, antecedent_events={"prior": replace(prior, user_id="u2")})
    assert not _claim_event_links(batch, contextual, antecedent_events={"prior": replace(prior, session_id="s2")})
    event.content += " Changed."
    assert not _claim_event_links(batch, claim, antecedent_events={})


def test_quoted_english_sentence_does_not_swallow_the_users_instruction():
    event = L2BatchEvent("chat", "My friend wrote: “Call me Alex.” Please call me Robin.")
    index = _index(event)
    assert index.by_ref["E1.S2"].text == "Please call me Robin."


def test_adjacent_trial_cannot_invalidate_a_preference_in_another_sentence():
    event = L2BatchEvent("chat", "咖啡是我的最爱。明天打算帮朋友试试红茶。")
    span = _index(event).by_ref["E1.S1"]
    claim = L2Phase1FactClaim(
        subject_ref="user:self", predicate="LIKES", object_ref="咖啡", object_type="food",
        evidence_text=span.text, supporting_event_ids=["chat"], evidence_span=span,
    )
    result = L2Phase1Result(fact_claims=[claim])
    assert ground_phase1_fact_claims(result, L2EventWindow(events=[event]))["kept"] == 1


@pytest.mark.parametrize("target,ref,authorized", [
    ("咖啡", "E1.S1", True),
    ("咖啡", "E1.S2", False),
    ("咖啡", None, False),
    ("抹茶", "E1.S2", False),
    ("抹茶", "E1.S1", False),
])
async def test_directive_requires_the_entity_surface_in_its_own_sentence(target, ref, authorized):
    from magi.memory.l2.self_report_review import review_self_report_claims
    from magi.memory.l2.models import L2Phase1Entity

    event = L2BatchEvent("chat", "请记住我喜欢咖啡。同事喜欢抹茶和咖啡。", source="chat")
    spans = _index(event).by_ref
    span = spans["E1.S1"]
    claim = L2Phase1FactClaim(
        subject_ref="user:self", predicate="LIKES", object_ref="food:42", object_type="food",
        evidence_text=span.text, supporting_event_ids=["chat"], evidence_span=span,
    )
    entity = L2Phase1Entity(surface=target, entity_type="food", resolved_id="food:42", evidence_span=spans.get(ref))
    result = L2Phase1Result(entities=[entity], fact_claims=[claim])

    async def supported(**kwargs):
        return {"reviews": [{
            "claim_index": 0, "verdict": "supported", "preference_scope": "general",
            "chat_action": "remember", "directive_ref": span.ref,
        }]}

    await review_self_report_claims(
        generate_json=supported, result=result, event_window=L2EventWindow(events=[event]), context_messages=[],
    )
    assert bool(result.fact_claims) == authorized
    assert (claim.chat_instruction is not None) == authorized
