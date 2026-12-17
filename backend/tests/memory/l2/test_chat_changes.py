"""Only completed chat work should expose receipts, without copying any content."""

import sqlite3

import pytest

from magi.memory.l2.corrections.service import MemoryCorrectionConflictError


async def prepare(store, event_id="e", status="completed"):
    await store.enqueue_projection_job(event_id=event_id, source="chat", event_type="user_message")
    with sqlite3.connect(store.db_path) as db:
        db.execute("UPDATE l2_projection_jobs SET status=? WHERE event_id=?", (status, event_id))


async def test_retention_is_fenced_by_completion_and_cannot_be_resurrected(l2_store_with_schema):
    store = l2_store_with_schema
    await prepare(store, status="running")
    repo = store.chat_changes
    source = {"event_id": "e", "subject_id": "user:local_user"}
    await repo.record_requests(["e"], leases=())
    assert await repo.read(**source) == ("pending", [])
    await prepare(store)
    status, changes = await repo.read(**source)
    assert status == "ready" and len(changes) == 1
    assert changes[0].assertion is None and changes[0].action == "remember"
    await repo.dismiss(changes[0])
    await repo.record_requests(["e"], leases=())
    assert await repo.read(**source) == ("empty", [])
    with pytest.raises(MemoryCorrectionConflictError):
        await repo.dismiss(changes[0])
    with sqlite3.connect(store.db_path) as db:
        db.execute("INSERT INTO memory_source_event_tombstones VALUES ('e', 'withdrawn', 42)")
        assert db.execute("SELECT count(*) FROM l2_chat_changes").fetchone() == (0,)
    assert not (await repo.read(**source, allow_manual_address=True))[1]


async def test_manual_address_is_bound_to_completed_guided_question(l2_store_with_schema):
    store = l2_store_with_schema
    repo = store.chat_changes
    source = {"event_id": "e", "subject_id": "user:local_user"}
    await prepare(store, status="failed")
    assert await repo.read(**source, allow_manual_address=True) == ("failed", [])
    await prepare(store)
    assert await repo.read(**source) == ("empty", [])
    status, changes = await repo.read(**source, allow_manual_address=True)
    assert status == "ready" and changes[0].action == "manual"
    await repo.dismiss(changes[0])
    assert await repo.read(**source, allow_manual_address=True) == ("empty", [])
