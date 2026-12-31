"""Verify source authority and evidence on the structured graph write path."""

from __future__ import annotations

import asyncio
import time

import pytest
from _shared.memory_events import projected_event
from _shared.memory_stores import build_memory_store
from magi.events.domain_payloads import SourceEventEmitted, TaskContext
from magi_plugin_sdk import ExtractionProfileSpec

from magi.events.events import EventTypes
from magi.memory.source_event_projection import build_source_memory_event
from magi.memory.evidence import EvidenceClass, classify_event_evidence, resolve_l2_policy
from magi.memory.l2.extraction_profiles import build_extraction_profile_registry
from magi.memory.l2.pipeline import L2Pipeline


def _make_user_event(event_id: str = "evt-user-1", content: str = "I like ramen"):
    """Build a MemoryEvent whose classification is USER_SELF_REPORT."""
    return projected_event(
        event_type=EventTypes.USER_MESSAGE, source='chat', author_type='user', content=content,
        user_id='u1', session_id='s1', event_id=event_id, correlation_id=f'corr-{event_id}',
        timestamp=time.time(),
    )


@pytest.mark.parametrize("structured", [None, [], ["FOLLOWS"]])
def test_structured_graph_candidates_include_evidence_class(structured):
    pipeline = L2Pipeline(None)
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
    classification = classify_event_evidence(event)

    prepared, _rejected = pipeline.graph_hints.build_structured_graph_candidates(
        event=event,
        profile=profile,
        policy=resolve_l2_policy(classification),
        evidence_event_ids=["evt-sgh"],
        catalog_name_index=None,
        classification=classification,
    )

    if structured == []:
        assert prepared == []
        return
    assert len(prepared) == 1
    assert prepared[0]["evidence_class"] == EvidenceClass.USER_SELF_REPORT.label


@pytest.mark.parametrize(
    "predicate,origin,kind,content,accepted",
    [
        ("LIKES", "source_explicit", "explicit_fact", "Favorite song: What a Wonderful World", True),
        ("LIKES", "source_explicit", "explicit_fact", "Favorite song: Why?", True),
        ("LIKES", "source_explicit", "interaction_evidence", "Starred a song", True),
        ("LISTENED", "source_structured", "interaction_evidence", "叫我小满", True),
        ("LIKES", "source_structured", "interaction_evidence", "Played the song", False),
        ("DISLIKES", "heuristic", "explicit_fact", "Skipped the song", False),
        ("INTERESTED_IN", "source_structured", "public_topology", "Category: music", False),
    ],
)
@pytest.mark.asyncio
async def test_source_fact_authority_is_independent_of_display_text(tmp_path, predicate, origin, kind, content, accepted):
    spec = ExtractionProfileSpec(
        profile_id="source.music", source_types=["music"],
        structured_allowed_entity_types=["media"], structured_allowed_predicates=[predicate],
    )
    event = build_source_memory_event(
        SourceEventEmitted(
            source_name="music", payload={}, context=TaskContext(None, None, None, "u1"),
            owner_user_id="u1", source_id="music.library",
            output_dict={"source_type": "music", "source_item_id": "track-1", "occurred_at": time.time()},
            projection_dict={"summary": content, "metadata": {"allow_llm_extraction": False}},
            policy_dict={"tom_depth": "topology_only"},
            metadata_dict={"fact_hints": [{
                "subject_ref": "user:self", "predicate": predicate,
                "object_ref": "media:小满", "object_type": "media",
                "fact_kind": kind, "origin_mode": origin,
            }]},
        ),
        event_id="source-song",
    )
    store = build_memory_store(
        persist_dir=str(tmp_path), enable_l0=False, enable_l3=False, enable_l4=False,
        l2_batch_flush_interval_seconds=0, extraction_profile_provider=lambda: [spec],
    )
    await store.initialize()
    try:
        await store.ingest_event(event)
        for _ in range(500):
            if store.get_l2_pipeline_stats()["extract_completed"]:
                break
            await asyncio.sleep(0.01)
        else:
            pytest.fail("The source event was not projected")
        edges = await store.l2.get_relationships(subject_id="user:u1")
        assert [(edge["predicate"], edge["object_id"]) for edge in edges] == (
            [(predicate, "media:小满")] if accepted else []
        )
    finally:
        await store.shutdown()
