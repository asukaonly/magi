"""External interest observations surface through graph-derived assertions."""

from __future__ import annotations

import json
import time

import pytest

from _shared.memory_events import projected_event
from magi.memory.l2.assertions.interest_aggregation import aggregate_interests
from memory.journeys.test_chinese_memory_journey import memory_at, wait_for_projection

from .test_pipeline import _FakeAdapter


def _external_interest_phase1() -> str:
    return json.dumps(
        {
            "entities": [
                {
                    "referent_kind": "entity",
                    "evidence_ref": "E1.S1",
                    "surface": "rock climbing",
                    "normalized_name": "rock climbing",
                    "entity_type": "activity",
                    "specificity": "concrete",
                    "resolved_id": None,
                    "is_new": True,
                    "alias_signals": [],
                    "confidence": 0.9,
                }
            ],
            "fact_claims": [
                {
                    "assertion_mode": "asserted",
                    "subject_ref": "user:self",
                    "predicate": "INTERESTED_IN",
                    "object_ref": "rock climbing",
                    "object_type": "activity",
                    "fact_kind": "stable_preference",
                    "temporal_cue": "unspecified",
                    "polarity": "positive",
                    "specificity": "concrete",
                    "evidence_ref": "E1.S1",
                    "confidence": 0.8,
                }
            ],
            "diagnostics": {"entity_status": "none"},
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [False, True], ids=["passive_browsing", "explicit_interests"])
async def test_external_interest_requires_source_authority(tmp_path, explicit):
    adapter = _FakeAdapter(_external_interest_phase1())
    store = memory_at(tmp_path, adapter)
    await store.initialize()
    try:
        now = time.time()
        for index, item in enumerate(("gear", "routes", "techniques")):
            hints = {
                "content_id": item,
                "structured_entity_hints": [{
                    "mention_text": "rock climbing", "entity_type": "activity",
                    "source_entity_key": "rock-climbing", "semantic_role": "topic",
                }],
                "structured_graph_hints": [{
                    "subject_ref": "user:self", "subject_type": "user", "predicate": "INTERESTED_IN",
                    "object_ref": "rock climbing", "object_type": "activity",
                    "fact_kind": "explicit_fact", "origin_mode": "source_explicit", "confidence": 0.95,
                }],
            } if explicit else {}
            result = await store.ingest_event(projected_event(
                event_type="SOURCE_EVENT", source="subscriptions" if explicit else "chrome_history",
                author_type="external", content_type="observation",
                content=f"selected rock climbing {item}" if explicit else f"browsed rock climbing {item} reviews",
                user_id="u1", source_item_id=f"web:{index}", event_id=f"observation-{index}",
                timestamp=now - (2 - index) * 86400, metadata_json=hints,
            ))
            assert result["l1_written"] and result["l2_job_enqueued"]
            await wait_for_projection(store, timeout=6, poll_interval=0.02)

        relationships = await store.l2.get_relationships(subject_id="user:u1", predicates=["INTERESTED_IN"])
        stats = await aggregate_interests(store.l2, l1_store=store.l1, entity_id="user:u1", min_observations=3)
        if not explicit:
            assert any("browsed rock climbing" in call["prompt"] for call in adapter.calls)
            assert not relationships
            assert not stats["topics_aggregated"]
            return
        assert len(relationships) == 1
        assert stats["topics_aggregated"] == 1
        snapshot = await store.l2.refresh_entity_snapshot(entity_id="user:u1", entity_type="user")
        preferences = snapshot["preferences"]
        pref, = [value for key, value in preferences.items() if key.startswith("interest.")]
        assert pref["value"] == "rock climbing"
        assert pref["family"] == "interest_profile"
        assert pref["source_tier"] == "inferred"
    finally:
        await store.shutdown()
