"""Exercise relationship retraction through the SQLite-backed cognition store."""

import aiosqlite
import pytest

from magi.memory.l2.store import L2CognitionStore


async def _observe(
    store: L2CognitionStore,
    event_ids: list[str],
    *,
    subject: str = "user:reader",
    at: float = 1_700_000_000,
) -> str:
    return await store.upsert_knowledge_edge(
        subject_id=subject,
        subject_type="user",
        predicate="CURRENT_LIVES_IN",
        object_id="place:osaka",
        object_type="place",
        evidence_event_ids=event_ids,
        confidence=0.02,
        observed_at=at,
        source_type="conversation",
        extraction_method="explicit",
    )


@pytest.mark.asyncio
async def test_retracting_old_events_preserves_all_remaining_support_after_restart(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    events = [f"event-{n:03}" for n in range(100)]
    for index, event_id in enumerate(events):
        edge_id = await _observe(store, [event_id], at=1_700_000_000 + index)
    other_id = await _observe(store, ["unrelated-event"], subject="user:neighbor")
    other = await store.get_relationship(triple_id=other_id)
    before = await store.get_relationship(triple_id=edge_id)
    assert before is not None and other is not None
    assert before["observation_count"] == 100
    assert len(before["evidence_event_ids"]) == 50
    assert events[0] not in before["evidence_event_ids"]

    await store.forget_source_events([events[0]], reason="user_delete_event")
    after = await store.get_relationship(triple_id=edge_id)
    assert after is not None and after["status"] == "active"
    assert after["observation_count"] == 99
    assert after["confidence"] == pytest.approx(1 - (1 - before["confidence"]) ** (99 / 100))
    assert len(after["evidence_event_ids"]) == 50
    assert set(after["evidence_event_ids"]) <= set(events[1:])
    history = await store.get_relationship_correction_history(triple_id=edge_id)

    reopened = L2CognitionStore(db_path=store.db_path)
    await reopened.initialize()
    await reopened.forget_source_events([events[0]], reason="user_delete_event")
    assert await reopened.get_relationship(triple_id=edge_id) == after
    assert await reopened.get_relationship_correction_history(triple_id=edge_id) == history

    await reopened.forget_source_events([events[1]], reason="user_delete_event")
    latest = await reopened.get_relationship(triple_id=edge_id)
    assert latest is not None and latest["status"] == "active"
    assert latest["observation_count"] == 98
    assert latest["confidence"] == pytest.approx(1 - (1 - before["confidence"]) ** (98 / 100))
    assert set(latest["evidence_event_ids"]) <= set(events[2:])
    assert await reopened.get_relationship(triple_id=other_id) == other


@pytest.mark.asyncio
async def test_retraction_uses_distinct_event_ids_across_multi_event_writes(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    events = [f"batch-{n:03}" for n in range(60)]
    await _observe(store, events[:30])
    edge_id = await _observe(store, events[25:], at=1_700_000_001)
    before = await store.get_relationship(triple_id=edge_id)
    assert before is not None
    assert before["observation_count"] == 2
    assert len(before["evidence_event_ids"]) == 50

    await store.forget_source_events(events[:3], reason="user_delete_event")
    after = await store.get_relationship(triple_id=edge_id)
    assert after is not None and after["status"] == "active"
    assert after["confidence"] == pytest.approx(1 - (1 - before["confidence"]) ** (57 / 60))
    assert 0 < after["observation_count"] <= before["observation_count"]
    assert set(after["evidence_event_ids"]) <= set(events[3:])
    async with aiosqlite.connect(store.db_path) as db:
        async with db.execute(
            """
            SELECT event_id FROM memory_claim_evidence_events
            WHERE target_kind = 'edge' AND claim_fingerprint = ?
              AND support_withdrawn_at IS NULL
            """,
            (after["claim_fingerprint"],),
        ) as cursor:
            assert {row[0] for row in await cursor.fetchall()} == set(events[3:])


@pytest.mark.asyncio
async def test_reimportable_events_return_only_after_an_explicit_observation(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    events = ["import-a", "import-b", "import-c"]
    for index, event_id in enumerate(events):
        edge_id = await _observe(store, [event_id], at=1_700_000_000 + index)
    for index, event_id in enumerate(events):
        await store.forget_source_events(
            [event_id],
            reason="history_import_deleted",
            persist_barrier=False,
            retain_replay_barriers=False,
        )
        edge = await store.get_relationship(triple_id=edge_id)
        assert edge is not None
        remaining = events[index + 1:]
        assert set(edge["evidence_event_ids"]) == set(remaining)
        assert edge["observation_count"] == len(remaining)
        assert edge["status"] == ("active" if remaining else "archived")

    assert await store.list_current_relationships(subject_id="user:reader") == []
    history = await store.get_relationship_correction_history(triple_id=edge_id)
    latest_version = history["versions"][-1]
    assert latest_version["status"] == "archived"
    assert latest_version["observation_count"] == 0
    reimported_id = await _observe(store, [events[0]])
    current = await store.list_current_relationships(subject_id="user:reader")
    assert [row["triple_id"] for row in current] == [reimported_id]
    assert current[0]["evidence_event_ids"] == [events[0]]
    assert current[0]["observation_count"] == 1
