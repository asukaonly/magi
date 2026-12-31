from __future__ import annotations

import time

from _shared.timeline import add_timeline_event, build_timeline_service
from magi.memory.l3.models import L3Candidate


async def test_context_bundle_builder_collects_cross_layer_evidence(context_memory) -> None:
    await add_timeline_event(context_memory, "evt-1", source="chat")
    await add_timeline_event(context_memory, "evt-9", owner="other")
    now = time.time()
    l2 = context_memory.l2
    for trait, ids in (("balance", ["evt-1"]), ("private", ["evt-1", "evt-9"])):
        await l2.upsert_assertion_candidate({
            "entity_id": "user:self", "entity_type": "user", "trait_family": "preference",
            "trait_name": trait, "trait_value": "focused", "confidence_score": 0.8,
            "evidence_events": ids, "volatility_index": 0.3, "source_domain": "chat",
            "inference_depth": "explicit", "validation_state": "tentative",
            "first_inferred_at": now, "last_validated_at": now,
        })
        await context_memory.l3.upsert_candidate(
            candidate=L3Candidate(
                summary_type="temporal", summary_category="day", content=trait, source_event_ids=ids,
            ),
            summary_overrides={"period_start": now - 3600, "period_end": now + 3600},
        )
        now += 86400
    edge_id = await l2.upsert_knowledge_edge(
        subject_id="user:self", subject_type="user", predicate="LIKES", object_id="person:friend",
        object_type="person", evidence_event_ids=["evt-1"], confidence=0.85,
        observed_at=1700, source_type="chat",
    )

    bundle = await build_timeline_service(context_memory).get_event_context_bundle(["evt-1"])
    assert bundle["anchor"]["anchor_id"] == "selection"
    assert [event["event_id"] for event in bundle["l1_events"]] == ["evt-1"]
    assert "episode_id" not in bundle
    assert bundle["l1_events"][0]["source_item_id"] == "evt-1"
    assertion, edge = bundle["l2_state_evidence"]
    assert assertion["trait_name"] == "balance"
    assert edge["triple_id"] == edge_id
    assert [row["content"] for row in bundle["l3_reflections"]] == ["balance"]
    assert bundle["l4_related_procedures"] == []
