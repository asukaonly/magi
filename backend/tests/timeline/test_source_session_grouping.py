"""Source grouping changes day presentation while preserving atomic evidence."""

from __future__ import annotations

import pytest

from _shared.memory_stores import build_memory_store
from _shared.timeline import build_timeline_service
from magi.awareness.source_store import source_object_identity
from magi.events.domain_payloads import SourceEventEmitted, TaskContext
from magi.memory.source_event_governance import source_revision_identity
from magi.memory.source_event_projection import build_source_memory_event
from magi.memory.unified_store import MemoryStoreTuning
from magi.timeline.cluster_builder import TimelineClusterBuilder


def _observation(event_id, timestamp, *, source="chrome_history", connection="work", key="page", gap=1800):
    item = source_object_identity(connection, source, event_id)
    payload = SourceEventEmitted(
        source_name=source, source_id=source, context=TaskContext(None, None, None, "user"), payload={},
        output_dict={
            "source_type": source, "source_item_id": item, "occurred_at": timestamp, "captured_at": timestamp,
            "tags": ["shared"],
            "domain_payload": {"source_connection_id": connection, "source_id": source, "source_object_version": "1"},
            "provenance": {"timeline_group": {"key": key, "gap_seconds": gap}},
        },
        projection_dict={"title": "Example", "summary": "Repeated preview"},
        policy_dict={"cognition_eligible": False},
        idempotency_key=source_revision_identity(item, "1"),
    )
    return build_source_memory_event(payload, event_id=event_id)


def _cluster(events):
    return TimelineClusterBuilder().build([
        {"timestamp": e.timestamp, "event_id": e.event_id, "source": e.source, "metadata_json": e.metadata_json}
        for e in events
    ], scale="day")


@pytest.mark.parametrize("gap", [0, -1, True, "60", None])
def test_disabled_and_malformed_hints_do_not_merge_by_shared_tags(gap):
    assert len(_cluster([_observation(str(i), 1000, gap=gap) for i in range(2)])) == 2


def test_grouping_scopes_interleaved_atoms_and_ignores_collection_order():
    observations = [
        _observation("visit-a", 100),
        _observation("git-a", 110, source="git_activity"),
        _observation("photo-a", 120, source="photo_library_directory", gap=90000),
        _observation("other-account", 130, connection="personal"),
        _observation("other-page", 135, key="other"),
        _observation("git-b", 140, source="git_activity"),
        _observation("visit-b", 1900),
        _observation("visit-later", 3701),
        _observation("photo-b", 7200, source="photo_library_directory", gap=90000),
    ]
    assert [c["source_event_ids"] for c in _cluster(reversed(observations))] == [
        ["visit-a", "visit-b"], ["git-a", "git-b"], ["photo-a", "photo-b"],
        ["other-account"], ["other-page"], ["visit-later"],
    ]


async def test_day_regroups_visible_members_after_withdrawing_a_bridge_observation(tmp_path):
    store = build_memory_store(
        persist_dir=str(tmp_path), enable_l0=False, enable_l2=False, enable_l3=False, enable_l4=False,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, async_embeddings=False),
    )
    await store.initialize(start_workers=False)
    try:
        for i in range(5):
            await store.l1.store(_observation(f"visit-{i}", 1_760_000_000 + i * 1200))
        service = build_timeline_service(store)

        async def get_day():
            return await service.get_viewport(scale="day", start=1_759_999_999, end=1_760_005_000, focus="self")

        viewport = await get_day()
        assert viewport["summary"]["event_count"] == 5
        (group,) = viewport["clusters"]
        assert group["source_event_ids"] == [f"visit-{i}" for i in range(5)]
        assert group["summary"] == "Repeated preview"
        assert len(group["representative_event_ids"]) == 3
        await store.forget_known_source_events(["visit-2"], reason="withdraw_visit")
        detail = await service.get_event_context_bundle(group["source_event_ids"])
        assert {item["event_id"] for item in detail["l1_events"]} == {"visit-0", "visit-1", "visit-3", "visit-4"}
        refreshed = await get_day()
        assert refreshed["summary"]["event_count"] == 4
        assert [c["source_event_ids"] for c in refreshed["clusters"]] == [
            ["visit-0", "visit-1"], ["visit-3", "visit-4"],
        ]
    finally:
        await store.shutdown()
