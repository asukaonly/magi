"""Request-scoped source ranges must survive grounding and locator creation."""

from dataclasses import replace

import pytest

from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1FactClaim, L2Phase1Result
from magi.memory.l2.pipeline.claim_grounding import ground_phase1_fact_claims
from magi.memory.l2.pipeline.claim_persistence import _evidence_locator, _selected_range
from magi.memory.l2.prompt_evidence_refs import evidence_ref_labels


def _index(*events):
    window = L2EventWindow(events=list(events))
    return ClaimSpanIndex.build(window, evidence_ref_labels(window, [{"event_id": "prior"}]))


def test_text_is_sliced_from_snapshot_without_normalizing_or_splitting_corrections():
    text = "你记错了，我希望你一直叫我小周，不是小舟。"
    event = L2BatchEvent("current", text + " \r\n  My name is Zoë. 今後はユキです！  ")
    index = _index(event)
    assert list(index.by_ref) == ["E1.S1", "E1.S2", "E1.S3"]
    assert [s.text for s in index.by_event["current"]] == [text, "My name is Zoë.", "今後はユキです！"]
    for span in index.by_ref.values():
        assert span.locate(event, span.text) == (span.start, span.end)
        assert event.content[span.start:span.end] == span.text
    assert index.by_ref["E1.S1"].end == len(text)
    assert index.by_ref["E1.S1"].locate(replace(event, content=event.content + "!"), text) is None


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
    locator = _evidence_locator(event.content, quote, selected=_selected_range(event, span, quote))
    assert locator["start"] == event.content.rindex(quote)
    assert locator["end"] == len(event.content)
    assert "evidence_span" not in claim.to_dict()
    assert L2Phase1FactClaim.from_dict({"_evidence_span": {"ref": "E2.S1"}}).evidence_span is None
    with pytest.raises(ValueError, match="changed"):
        _selected_range(first, span, quote)
    assert ground_phase1_fact_claims(result, L2EventWindow(events=[first]))["rejected"] == 1
