"""Phase 1 Task 4: extraction pipeline must propagate `evidence_class`.

These tests target the candidate-builder helpers that construct edge dicts
which eventually become `knowledge_graph` rows via `**candidate` unpacking
in `_upsert_knowledge_edges`. After Task 4, every dict produced by these
helpers must include `evidence_class=classification.evidence_class`.

If the value is missing or `None`, the column on the row will stay NULL
even after Tasks 2-3 added the column and write-path kwarg.
"""

from __future__ import annotations

from _shared.memory_events import projected_event
import time
from types import SimpleNamespace

import pytest
from magi_plugin_sdk import ExtractionProfileSpec

from magi.events.events import EventTypes
from magi.memory.evidence import EvidenceClass


def _make_user_event(event_id: str = "evt-user-1", content: str = "I like ramen"):
    """Build a MemoryEvent whose classification is USER_SELF_REPORT."""
    return projected_event(
        event_type=EventTypes.USER_MESSAGE, source='chat', author_type='user', content=content,
        user_id='u1', session_id='s1', event_id=event_id, correlation_id=f'corr-{event_id}',
        timestamp=time.time(),
    )


def _classification(label: str) -> SimpleNamespace:
    """Minimal stand-in for `EvidenceClassification` carrying only the label."""
    return SimpleNamespace(evidence_class=label)


@pytest.mark.parametrize("structured", [None, [], ["FOLLOWS"]])
def test_structured_graph_candidates_include_evidence_class(structured):
    """`_build_structured_graph_candidates` must stamp `evidence_class` on prepared edges.

    The direct-write path also persists to `knowledge_graph` (via
    `_direct_write_graph_candidates` → `_upsert_knowledge_edges`), so it must
    carry the evidence_class too.
    """
    from magi.memory.l2.extraction_profiles import build_extraction_profile_registry
    from magi.memory.l2.pipeline import L2Pipeline

    pipeline = L2Pipeline(None)
    classification = _classification(EvidenceClass.USER_SELF_REPORT.label)

    # Build an event whose metadata carries a structured_graph_hint that should
    # convert into a direct-write candidate.
    event = _make_user_event(event_id="evt-sgh", content="follow")
    event.metadata_json = {
        "structured_graph_hints": [
            {
                "assertion_mode": "asserted",
                "subject_ref": "user:u1",
                "subject_type": "user",
                "predicate": "FOLLOWS",
                "object_ref": "person:alice",
                "object_type": "person",
                "fact_kind": "public_topology",
                "origin_mode": "source_structured",
                "confidence": 0.95,
            }
        ]
    }

    spec = ExtractionProfileSpec(
        profile_id="source.contacts", source_types=["contacts"],
        allowed_entity_types=["person"], allowed_predicates=["FOLLOWS"],
        structured_allowed_predicates=structured,
    )
    profile = build_extraction_profile_registry([spec])[spec.profile_id]
    policy = SimpleNamespace(allow_graph_write=True, graph_scope="full")

    prepared, _rejected = pipeline.graph_hints.build_structured_graph_candidates(
        event=event,
        profile=profile,
        policy=policy,
        evidence_event_ids=["evt-sgh"],
        catalog_name_index=None,
        classification=classification,
    )

    if structured == []:
        assert prepared == []
        return
    assert len(prepared) == 1
    assert prepared[0]["evidence_class"] == EvidenceClass.USER_SELF_REPORT.label
