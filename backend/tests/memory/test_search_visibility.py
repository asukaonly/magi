"""Discovery snapshots must see changes that do not change the row count."""

import sqlite3
from unittest.mock import AsyncMock

import pytest

from magi.memory import history_governance
from magi.memory.forgetting import ForgetSelector
from magi.memory.forgetting.repository import ForgetOperationRepository
from magi.memory.history_governance import search_visibility
from magi.memory.history_scan import HistoryScan
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.memory.personal_history import HistoryChanged, PersonalHistory
from .test_durable_forgetting import _build_memory
from .test_personal_history import add, history as history


async def _discovery(history):
    store = OrganizationStore(history.memory.memory_db_path, history.user_id)
    scan = HistoryScan(history, EventHistoryQuery(history.user_id, 0), False, store)
    await scan.pin_discovery()
    return scan


async def _ids(scan):
    return [row["event_id"] async for batch in scan.batches() for row in batch]


async def test_discovery_ignores_calendar_pair_and_other_owner_decisions_before_ranking(history, monkeypatch):
    for key in ("a", "b"):
        await add(history, key)
    store = OrganizationStore(history.memory.memory_db_path, history.user_id)
    await store.respond("less", ["a"], None)
    await store.respond("unrelated", ["a", "b"], None)
    await OrganizationStore(store.path, "other").respond("dismiss", ["b"], None)
    assert await store.omitted_previews(["a", "b"]) == {"a"}
    assert await store.anchor_rejections("a") == {("a", "b")}

    scan = await _discovery(history)
    assert not scan.visibility.omissions
    monkeypatch.setattr(scan.store, "omitted_previews", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(history_governance, "history_references", lambda _: pytest.fail("Unexpected lineage read"))
    assert await _ids(scan) == ["b", "a"]
    await store.respond("dismiss", ["b"], None)
    with pytest.raises(HistoryChanged):
        await scan.verify()
    scan = await _discovery(history)
    assert scan.visibility.omissions
    assert await _ids(scan) == ["a"]
    await scan.verify()


async def test_only_hidden_or_excluded_members_require_discovery_omission_probes(history):
    await add(history, "a")
    with sqlite3.connect(history.memory.memory_db_path) as db:
        db.execute("""INSERT INTO experiences(experience_id,status,owner_id,time_start,time_end,
                   source_event_count,created_at,updated_at) VALUES('trip','active','u1',1,2,1,1,1)""")
        db.execute("""INSERT INTO experience_members(experience_id,member_type,member_id,occurred_at,added_at)
                      VALUES('trip','event','a',1,1)""")
        db.commit()
        scan = await _discovery(history)
        assert not scan.visibility.omissions
        assert await _ids(scan) == ["a"]
        assert await scan.store.omitted_previews(["a"], unsaved_only=True) == {"a"}
        for status, role in (("active", "excluded"), ("hidden", "core")):
            db.execute("UPDATE experiences SET status=?", (status,))
            db.execute("UPDATE experience_members SET role=?", (role,))
            db.commit()
            with pytest.raises(HistoryChanged):
                await scan.verify()
            scan = await _discovery(history)
            assert scan.visibility.omissions
            assert await _ids(scan) == []


async def test_correction_probes_are_independent_of_withdrawals_and_fail_closed(history, monkeypatch):
    for key in ("a", "b"):
        await add(history, key)
    with sqlite3.connect(history.memory.memory_db_path) as db:
        db.execute("""INSERT INTO memory_corrections(
           correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
           correction_kind,before_json,source_event_id,created_at
           ) VALUES('fix','request','u1','assertion','target','slot','finger','record_error','{}','b',1)""")
        db.execute("""INSERT INTO memory_correction_evidence_events(correction_id,event_id,target_kind,created_at)
                      VALUES('fix','a','assertion',1)""")
        db.commit()
        scan = await _discovery(history)
        assert scan.visibility.corrections and not scan.visibility.sources
        monkeypatch.setattr(history_governance, "history_references", lambda _: pytest.fail("Unexpected lineage read"))
        monkeypatch.setattr(history_governance, "source_forget_ranges", AsyncMock(side_effect=AssertionError))
        assert await _ids(scan) == ["b"]
        db.execute("INSERT INTO memory_correction_evidence_fail_closed VALUES('fix',1)")
        db.commit()
        with pytest.raises(HistoryChanged):
            await scan.verify()
        assert await _ids(await _discovery(history)) == []


async def test_range_and_lineage_barriers_can_be_active_independently(history, monkeypatch):
    await add(history, "a", 100)
    await add(history, "b", 200)
    repo = ForgetOperationRepository(history.memory.memory_db_path)
    operation = await repo.create_or_reuse(
        selector=ForgetSelector.time_range(start=99, end=100, delete_l1_events=True),
        reason="test", reuse_completed=False,
    )
    assert await repo.claim(operation.operation_id, owner="local", lease_seconds=60, force=False)
    assert await repo.persist_time_range_barrier(operation)
    scan = await _discovery(history)
    assert scan.visibility.ranges and not scan.visibility.sources
    with monkeypatch.context() as guards:
        guards.setattr(history_governance, "history_references", lambda _: pytest.fail("Unexpected lineage read"))
        assert await _ids(scan) == ["b"]
    with sqlite3.connect(history.memory.memory_db_path) as db:
        db.execute("DELETE FROM memory_time_range_forget_barriers")
        db.execute("INSERT INTO memory_source_event_tombstones VALUES('b','test',1)")
    scan = await _discovery(history)
    assert scan.visibility.sources and not scan.visibility.ranges
    monkeypatch.setattr(history_governance, "source_forget_ranges", AsyncMock(side_effect=AssertionError))
    assert await _ids(scan) == ["a"]


async def test_visibility_fence_rejects_replace_rollback_and_restore(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        history = PersonalHistory(memory, user_id="u1", client_id="local-owner")
        scan = HistoryScan(history, EventHistoryQuery("u1", watermark=0), False, None)
        await scan.pin_discovery()
        assert not scan.visibility.sources
        with sqlite3.connect(memory.memory_db_path) as db:
            db.execute("INSERT INTO memory_source_event_tombstones VALUES('first','op',1)")
            db.commit()
            current = await search_visibility(memory, None)
            assert current.sources
            db.execute("UPDATE memory_source_event_tombstones SET event_id='second'")
            db.rollback()
            assert await search_visibility(memory, None) == current
            db.execute("UPDATE memory_source_event_tombstones SET event_id='second'")
            db.commit()
            assert (await search_visibility(memory, None)).revision > current.revision
            db.execute("DELETE FROM memory_source_event_tombstones")
        with pytest.raises(HistoryChanged):
            await scan.verify()
    finally:
        await memory.shutdown()


async def test_visibility_updates_do_not_inflate_forget_counts(tmp_path):
    from magi.core.sqlite import sqlite_connection_async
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
