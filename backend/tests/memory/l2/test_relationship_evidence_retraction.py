"""Exercise relationship retraction through the SQLite-backed cognition store."""

import aiosqlite
import pytest

from magi.memory.l2.store import L2CognitionStore
from magi.memory.source_event_governance import source_event_tombstone_ids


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


async def _active_ledger_and_version_count(db_path: str) -> tuple[set[str], int]:
    async with aiosqlite.connect(db_path) as db:
        async with db.execute(
            """SELECT event_id FROM memory_claim_evidence_events
               WHERE target_kind = 'edge' AND support_withdrawn_at IS NULL"""
        ) as cursor:
            event_ids = {row[0] async for row in cursor}
        async with db.execute("SELECT COUNT(*) FROM knowledge_graph_versions") as cursor:
            row = await cursor.fetchone()
            assert row is not None
    return event_ids, int(row[0])


@pytest.mark.asyncio
async def test_batch_snapshot_failure_rolls_back_relationships_and_evidence(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    batch = [
        {
            "subject_id": subject, "subject_type": "user", "predicate": "CURRENT_LIVES_IN",
            "object_id": "place:osaka", "object_type": "place", "evidence_event_ids": [event],
            "confidence": 0.7, "observed_at": 1_700_000_000, "source_type": "conversation",
        }
        for subject, event in [("user:reader", "first"), ("user:neighbor", "second")]
    ]
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute(
            """CREATE TRIGGER fail_second_version BEFORE INSERT ON knowledge_graph_versions
               WHEN NEW.subject_id = 'user:neighbor'
               BEGIN SELECT RAISE(ABORT, 'unavailable snapshot'); END"""
        )
    with pytest.raises(aiosqlite.IntegrityError, match="unavailable snapshot"):
        await store.upsert_knowledge_edges(batch)

    reopened = L2CognitionStore(db_path=store.db_path)
    assert await reopened.list_current_relationships(subject_id="user:reader") == []
    assert await reopened.list_current_relationships(subject_id="user:neighbor") == []
    assert await _active_ledger_and_version_count(store.db_path) == (set(), 0)
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute("DROP TRIGGER fail_second_version")

    first, second = await store.upsert_knowledge_edges(batch)
    assert await _active_ledger_and_version_count(store.db_path) == ({"first", "second"}, 2)
    for triple_id in [first, second]:
        relationship = await reopened.get_relationship(triple_id=triple_id)
        assert relationship is not None and relationship["status"] == "active"


@pytest.mark.asyncio
async def test_retraction_snapshot_failure_leaves_support_for_retry(
    l2_store_with_schema: L2CognitionStore,
) -> None:
    store = l2_store_with_schema
    edge_id = await _observe(store, ["kept", "removed"])
    before = await store.get_relationship(triple_id=edge_id)
    assert before is not None
    ledger, version_count = await _active_ledger_and_version_count(store.db_path)
    assert ledger == {"kept", "removed"}
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute(
            """CREATE TRIGGER fail_next_version BEFORE INSERT ON knowledge_graph_versions
               BEGIN SELECT RAISE(ABORT, 'unavailable snapshot'); END"""
        )
    with pytest.raises(aiosqlite.IntegrityError, match="unavailable snapshot"):
        await store.forget_source_events(["removed"], reason="user_delete_event")

    reopened = L2CognitionStore(db_path=store.db_path)
    assert await reopened.get_relationship(triple_id=edge_id) == before
    assert await _active_ledger_and_version_count(store.db_path) == (ledger, version_count)
    async with aiosqlite.connect(store.db_path) as db:
        assert await source_event_tombstone_ids(db, ["removed"]) == set()
        await db.execute("DROP TRIGGER fail_next_version")
    await reopened.forget_source_events(["removed"], reason="user_delete_event")
    after = await store.get_relationship(triple_id=edge_id)
    assert after is not None and after["evidence_event_ids"] == ["kept"]
    assert await _active_ledger_and_version_count(store.db_path) == ({"kept"}, version_count + 1)
    async with aiosqlite.connect(store.db_path) as db:
        assert await source_event_tombstone_ids(db, ["removed"]) == {"removed"}
