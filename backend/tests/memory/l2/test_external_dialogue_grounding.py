"""Third-party prose cannot create a speaker identity or claim user authorship."""

from types import SimpleNamespace

import pytest

from magi.memory.l2.batch_models import L2BatchEvent, L2EventWindow
from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.phase1_models import L2Phase1Result
from magi.memory.l2.pipeline.claim_grounding import normalize_phase1_claim_contract
from magi.memory.l2.pipeline.runtime import L2Pipeline
from magi.memory.l2.prompt_evidence_refs import evidence_ref_labels


def external(content):
    return L2BatchEvent(
        event_id="external", source="external.feed", event_type="SourceObservation",
        author_type="external", content=content,
    )


def proposal(ref, subject="user:self", kind="user"):
    return {
        "subject_ref": subject, "subject_type": kind, "predicate": "LIKES",
        "object_ref": "DIIV", "object_type": "group", "evidence_ref": ref,
        "assertion_mode": "asserted", "temporal_cue": "stable", "fact_kind": "stable_preference",
    }


def ground(events, proposals):
    window = L2EventWindow(events=events)
    claims = {"fact_claims": proposals}
    normalize_phase1_claim_contract(
        claims, window, claim_spans=ClaimSpanIndex.build(window, evidence_ref_labels(window, [])),
    )
    result = L2Phase1Result.from_dict(claims)
    batch = SimpleNamespace(event_window=window, stored_event=events[0], context_messages=[])
    L2Pipeline(None).extraction._ground_phase1_result(batch, result)
    return result


@pytest.mark.parametrize("source", [
    'Alice said, "I love jazz."',
    'Alice said, "I like DIIV."',
    'Alice said, "I love jazz."\nBob said, "I like DIIV."',
    '小林说：“我喜欢 DIIV。”',
])
def test_unrelated_source_cannot_drop_or_redirect_a_user_fact(source):
    message = L2BatchEvent(
        event_id="owner", source="chat", event_type="UserMessage", author_type="user", content="I like DIIV.",
    )
    result = ground([message, external(source)], [proposal("E1.S1")])
    assert [(c.subject_ref, c.supporting_event_ids) for c in result.fact_claims] == [("user:self", ["owner"])]
    assert result.entities == []


@pytest.mark.parametrize(("subject", "kind"), [
    ("user:self", "user"), ("user:local_user", "person"), ("self", "user"), ("owner", "user"),
])
@pytest.mark.parametrize("source", ['Alice said, "I like DIIV."', "I like DIIV.", "A&B：我喜欢 DIIV。"])
def test_external_prose_cannot_assert_a_user_fact(source, subject, kind):
    result = ground([external(source)], [proposal("E1.S1", subject, kind)])
    assert not result.fact_claims
    assert not result.entities


def test_third_party_claim_keeps_its_selected_occurrence_and_subject():
    event = external('Alice said, "I love jazz."\nBob said, "I like DIIV."')
    result = ground([event], [proposal("E1.S2", "person:bob", "person")])
    claim, = result.fact_claims
    assert claim.subject_ref == "person:bob"
    assert claim.evidence_text == 'Bob said, "I like DIIV."'
    assert not result.entities
