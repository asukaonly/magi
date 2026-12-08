"""A stale background computation cannot overwrite newer user or source evidence."""
import asyncio
import time

import pytest

from magi.core.sqlite import sqlite_connection_async


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["confirmation", "evidence"])
async def test_stale_reconcile_is_neither_written_nor_published(l2_store_with_schema, monkeypatch, mutation):
    store = l2_store_with_schema
    now = time.time()
    candidate = {
        "entity_id": "user:local_user", "entity_type": "user",
        "trait_name": "identity.preferred_name", "trait_family": "identity_profile",
        "trait_value": "River", "confidence_score": 0.5, "volatility_index": 0.2,
        "evidence_events": ["event-a"], "first_inferred_at": now - 1,
        "last_validated_at": now, "source_domain": "user_authored",
        "inference_depth": "direct", "temporal_scope": "stable",
    }
    assertion_id = await store.upsert_assertion_candidate(candidate)
    original = await store.get_tom_assertion(assertion_id=assertion_id)
    read_complete, resume_write = asyncio.Event(), asyncio.Event()
    original_write = store.reconciliation._write_reconciled_assertions

    async def delayed(writes):
        read_complete.set()
        await resume_write.wait()
        return await original_write(writes)

    monkeypatch.setattr(store.reconciliation, "_write_reconciled_assertions", delayed)
    task = asyncio.create_task(store.reconcile_entity(entity_id="user:local_user"))
    try:
        await asyncio.wait_for(read_complete.wait(), timeout=2)
        if mutation == "confirmation":
            await store.apply_user_feedback(assertion_id=assertion_id, feedback="confirmed")
        else:
            await store.upsert_assertion_candidate({**candidate, "evidence_events": ["event-b"]})
        # Simulate a coarse/frozen wall clock: timestamps alone are not revisions.
        async with sqlite_connection_async(store.db_path) as db:
            await db.execute("UPDATE tom_trait_assertions SET updated_at = ? WHERE assertion_id = ?", (original["updated_at"], assertion_id))
            await db.commit()
        authoritative = await store.get_tom_assertion(assertion_id=assertion_id)
        resume_write.set()
        assert await asyncio.wait_for(task, timeout=2) == []
        current = await store.get_tom_assertion(assertion_id=assertion_id)
        assert current == authoritative
        if mutation == "confirmation":
            assert current["validation_state"] == "stable"
            assert current["user_feedback"] == "confirmed"
        else:
            assert set(current["evidence_events"]) == {"event-a", "event-b"}
        # The next pass can publish an outcome computed from the new state.
        assert len(await store.reconcile_entity(entity_id="user:local_user")) == 1
    finally:
        resume_write.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_stale_sweep_resumes_tied_entities_without_touching_unchanged_rows(l2_store_with_schema):
    from unittest.mock import AsyncMock

    from magi.memory.l2.entities.maintenance import L2EntityMaintenance, L2EntityMaintenanceStats

    store = l2_store_with_schema
    for entity_id in ("user:a", "user:b", "user:c"):
        candidate = {
            "entity_id": entity_id, "entity_type": "user",
            "trait_name": "stress_level", "trait_family": "stress", "trait_value": "high",
            "evidence_events": ["event-a"], "source_domain": "chat",
            "volatility_index": 0.5, "inference_depth": "direct",
            "first_inferred_at": 100.0, "last_validated_at": 100.0,
        }
        await store.upsert_assertion_candidate(candidate)
        await store.reconcile_entity(entity_id=entity_id)
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute("UPDATE tom_trait_assertions SET updated_at = 1")
        await db.commit()

    store.reconcile_entity = AsyncMock(wraps=store.reconcile_entity)
    store.refresh_entity_snapshot = AsyncMock()
    maintenance = L2EntityMaintenance(db_path=store.db_path, cognition_store=store)
    maintenance.RECONCILE_BATCH_SIZE = 1
    maintenance.RECONCILE_MAX_TOTAL = 2
    stats = L2EntityMaintenanceStats()
    await maintenance._reconcile_stale_entities(stats)
    assert maintenance.reconcile_after_rowid > 0
    await maintenance._reconcile_stale_entities(stats)
    assert maintenance.reconcile_after_rowid == 0
    assert [c.kwargs["entity_id"] for c in store.reconcile_entity.await_args_list] == [
        "user:a", "user:b", "user:c",
    ]
    store.refresh_entity_snapshot.assert_not_awaited()
    assert await store.reconcile_entity(entity_id="user:a")
    assert (await store.list_tom_assertions(entity_id="user:a"))[0]["updated_at"] == 1
