"""Discovery snapshots must see changes that do not change the row count."""

import sqlite3

import pytest

from magi.memory.history_governance import search_visibility
from magi.memory.history_scan import HistoryScan
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.personal_history import HistoryChanged, PersonalHistory
from .test_durable_forgetting import _build_memory


async def test_visibility_fence_rejects_replace_rollback_and_restore(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
        scan = HistoryScan(history, EventHistoryQuery("u1", watermark=0), False, None)
        await scan.pin_discovery()
        assert scan.visibility[1]
        with sqlite3.connect(memory.memory_db_path) as db:
            db.execute("INSERT INTO memory_source_event_tombstones VALUES('first','op',1)")
            db.commit()
            current = await search_visibility(memory)
            assert not current[1]
            db.execute("UPDATE memory_source_event_tombstones SET event_id='second'")
            db.rollback()
            assert await search_visibility(memory) == current
            db.execute("UPDATE memory_source_event_tombstones SET event_id='second'")
            db.commit()
            assert (await search_visibility(memory))[0] > current[0]
            db.execute("DELETE FROM memory_source_event_tombstones")
        with pytest.raises(HistoryChanged):
            await scan.verify()
    finally:
        await memory.shutdown()


async def test_visibility_updates_do_not_inflate_forget_counts(tmp_path):
    from magi.core.sqlite import sqlite_connection_async
    from magi.memory.forgetting.repository import ForgetOperationRepository
    from magi.memory.source_event_governance import (
        promote_source_event_entity_projection_candidates, tombstone_source_event_ids,
    )
    from .test_durable_forgetting import _create_lease_operation, apply_memory_shared_schema

    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    repo = ForgetOperationRepository(path)
    operation = await _create_lease_operation(repo, event_id="a")
    key = operation.operation_id
    assert await repo.claim(key, owner="local", lease_seconds=60, force=False)
    await repo.persist_projection_block_page(
        key, block_kind="entity_projection_candidate", target_id="person",
        event_ids=["a", "b", "c"], cursor="c",
    )
    async with sqlite_connection_async(path) as db:
        for ids, expected in [(["a", "b", "a"], 2), (["a", "c"], 1), (["b"], 0)]:
            assert await tombstone_source_event_ids(db, event_ids=ids, reason="test", created_at=1) == expected
        for expected in (1, 0):
            assert await promote_source_event_entity_projection_candidates(
                db, ["a"], entity_ids=["person"],
            ) == expected
        await db.commit()
    for expected in (2, 0):
        assert await repo.promote_entity_projection_candidates(
            key, target_id="person", event_ids=["a", "b", "c"],
        ) == expected
