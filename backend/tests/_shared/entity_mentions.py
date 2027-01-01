"""Build explicitly cited entity proposals for resolver tests below the wire boundary."""

from collections.abc import Sequence

from magi.memory.event_contracts import MemoryEvent
from magi.memory.l2.claim_spans import ClaimSpanIndex
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2Phase1Result
from magi.memory.l2.prompt_evidence_refs import evidence_ref_labels


def cited_entities(
    events: Sequence[L2BatchEvent | MemoryEvent], result: L2Phase1Result, *refs: str,
) -> tuple[L2EventWindow, L2Phase1Result]:
    window = L2EventWindow(events=[
        event if isinstance(event, L2BatchEvent) else L2BatchEvent.from_dict(event.to_dict())
        for event in events
    ])
    index = ClaimSpanIndex.build(window, evidence_ref_labels(window, None))
    if len(refs) == 1:
        refs = refs * len(result.entities)
    for entity, ref in zip(result.entities, refs, strict=True):
        span = index.by_ref[ref]
        assert entity.surface in span.text
        entity.evidence_span = span
    return window, result
