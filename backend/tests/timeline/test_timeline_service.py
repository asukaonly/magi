from __future__ import annotations

import pytest

from _shared.timeline import add_timeline_event, build_timeline_service


async def test_episode_context_includes_late_evidence_and_requires_every_member(context_memory) -> None:
    ids = [f"member-{idx:02d}" for idx in range(25)]
    for key in ids:
        await add_timeline_event(context_memory, key)
    await context_memory.l2.create_episode(episode_id="ep-1", status="active", time_start=1000, time_end=2000)
    await context_memory.l2.add_episode_events(episode_id="ep-1", event_ids=ids)
    await context_memory.l2.upsert_knowledge_edge(
        subject_id="user:self", subject_type="user", predicate="USES",
        object_id="software:sqlite", object_type="software", evidence_event_ids=[ids[-1]],
        confidence=0.85, observed_at=1700, source_type="chat",
    )
    service = build_timeline_service(context_memory)
    bundle = await service.get_context_bundle("episode:ep-1")
    assert bundle["episode_id"] == "ep-1"
    assert bundle["anchor"]["anchor_type"] == "episode"
    assert [event["event_id"] for event in bundle["l1_events"]] == ids
    assert [edge["evidence_events"] for edge in bundle["l2_state_evidence"]] == [[ids[-1]]]

    await add_timeline_event(context_memory, "private", owner="other")
    await context_memory.l2.add_episode_events(episode_id="ep-1", event_ids=["private"])
    assert await service.get_context_bundle("episode:ep-1") is None


@pytest.mark.parametrize("archives", [True, False])
async def test_missing_archive_reader_does_not_change_owner_visibility(context_memory, archives, monkeypatch):
    await add_timeline_event(context_memory, "other", owner="other")
    await add_timeline_event(context_memory, "mine")
    await add_timeline_event(context_memory, "deleted")
    await context_memory.forget_known_source_events(["deleted"], reason="withdraw")
    if not archives:
        monkeypatch.setattr(context_memory, "archives", None)
    service = build_timeline_service(context_memory)
    assert await service.get_context_bundle("other") is None
    assert await service.get_context_bundle("deleted") is None
    group = await service.get_event_context_bundle(["other", "deleted", "mine"])
    assert group["anchor"]["source_event_ids"] == ["mine"]
    detail = await service.get_context_bundle("mine")
    assert detail["anchor"]["summary"] == detail["l1_events"][0]["summary"]
