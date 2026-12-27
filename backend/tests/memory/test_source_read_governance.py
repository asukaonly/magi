"""A live read cannot bypass source-identity tombstones or clear generations."""
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from magi.core.sqlite import sqlite_connection_async
from magi.memory.clear_generation import advance_memory_clear_generation
from magi.memory.source_event_governance import business_source_references, tombstone_source_event_ids
from magi.memory.source_read_governance import EvidenceRead, SourceReadGovernance


@asynccontextmanager
async def guard():
    yield


@pytest.mark.asyncio
async def test_live_object_identity_obeys_durable_forgetting(runtime_paths_with_schema):
    path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    boundary = await governance.capture()
    args = dict(source_type="mail", source_item_id="source:stable-account-object", occurred_at=100, event_ids=[])
    assert await governance.visible(boundary, **args)
    async with sqlite_connection_async(path) as db:
        await tombstone_source_event_ids(db, event_ids=business_source_references(
            source="mail", event_type="SOURCE_EVENT", source_item_id=args["source_item_id"]),
            reason="user_forget", created_at=200)
        await db.commit()
    assert not await governance.visible(boundary, **args)
    assert await governance.visible(boundary, **{**args, "source_item_id": "source:another-account-object"})


@pytest.mark.asyncio
async def test_clear_during_query_and_pre_clear_content_are_blocked(runtime_paths_with_schema):
    path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    old = await governance.capture()
    async with sqlite_connection_async(path) as db:
        await advance_memory_clear_generation(db, updated_at=200)
        await db.commit()
    assert not await governance.unchanged(old)
    fresh = await governance.capture()
    for occurred_at in (None, 100):
        assert not await governance.visible(fresh, source_type="mail", source_item_id="new", occurred_at=occurred_at, event_ids=[])
    assert await governance.visible(fresh, source_type="mail", source_item_id="new", occurred_at=300, event_ids=[])


@pytest.mark.asyncio
async def test_time_range_and_correction_lineage_apply_to_live_versions(runtime_paths_with_schema):
    from unittest.mock import AsyncMock
    path = runtime_paths_with_schema.memory_db_path
    l2 = SimpleNamespace(db_path=str(path), active_correction_evidence_event_ids=AsyncMock(return_value=set()))
    memory = SimpleNamespace(memory_db_path=path, l2=l2, memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    boundary = await governance.capture()
    args = dict(source_type="mail", source_item_id="object", occurred_at=100, event_ids=["old-version"])
    assert await governance.visible(boundary, **args)
    l2.active_correction_evidence_event_ids.return_value = {"old-version"}
    assert not await governance.visible(boundary, **args)
    assert await governance.visible(boundary, **args, historical=True)
    l2.active_correction_evidence_event_ids.return_value = set()
    async with sqlite_connection_async(path) as db:
        await db.execute("""INSERT INTO memory_forget_operations
            (operation_id, selector_kind, selector_hash, selector_json, reason, status, phase, created_at, updated_at)
            VALUES ('range', 'time_range', 'hash', '{}', 'user_forget', 'completed', 'completed', 200, 200)""")
        await db.execute("""INSERT INTO memory_time_range_forget_barriers
            (operation_id, target_id, selector_hash, range_start, range_end, delete_l1_events, reason, created_at)
            VALUES ('range', 'time:range', 'hash', 90, 110, 1, 'user_forget', 200)""")
        await db.commit()
    assert not await governance.unchanged(boundary)
    boundary = await governance.capture()
    assert not await governance.visible(boundary, **args)
    assert not await governance.visible(boundary, **args, historical=True)
    assert not await governance.visible(boundary, **{**args, "occurred_at": None})
    assert await governance.visible(boundary, **{**args, "occurred_at": 120})


@pytest.mark.asyncio
async def test_live_reads_cannot_restore_erased_version_without_cached_event_ids(runtime_paths_with_schema):
    from magi.memory.source_event_governance import source_revision_identity
    path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    identity = "source:" + "a" * 64
    async with sqlite_connection_async(path) as db:
        await tombstone_source_event_ids(
            db, event_ids=[source_revision_identity(identity, "old")], reason="removed", created_at=200,
        )
        await db.commit()
    boundary = await governance.capture()
    args = dict(source_type="mail", source_item_id=identity, occurred_at=100, event_ids=[])
    assert not await governance.visible(boundary, **args, source_version="old")
    assert await governance.visible(boundary, **args, source_version="updated")


@pytest.mark.asyncio
async def test_retained_candidate_count_does_not_multiply_governance_round_trips(
    runtime_paths_with_schema, monkeypatch,
):
    from unittest.mock import AsyncMock, Mock

    from magi.memory import source_read_governance as module

    path = runtime_paths_with_schema.memory_db_path
    lookup = AsyncMock(return_value=set())
    memory = SimpleNamespace(
        memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0,
        l2=SimpleNamespace(db_path=str(path), active_correction_evidence_event_ids=lookup),
    )
    governance = SourceReadGovernance(memory)
    boundary = await governance.capture()
    opened = Mock(wraps=sqlite_connection_async)
    monkeypatch.setattr(module, "sqlite_connection_async", opened)
    rows = [
        EvidenceRead("mail", "source:" + str(i).zfill(64), 100 + i, (f"e-{i}",), source_version="1")
        for i in range(100)
    ]
    assert await governance.all_visible(boundary, rows)
    lookup.assert_awaited_once_with([f"e-{i}" for i in range(100)])
    assert opened.call_count == 2  # One barrier read, one final boundary check.

    lookup.return_value = {"e-4"}
    rows[4] = replace(rows[4], historical=True)
    assert await governance.all_visible(boundary, rows)
    assert not await governance.all_visible(boundary, [*rows, replace(rows[4], historical=False)])
    lookup.side_effect = RuntimeError("Unavailable corrections")
    assert not await governance.all_visible(boundary, [rows[4]])


@pytest.mark.asyncio
async def test_batch_preserves_individual_occurrences_and_rechecks_generation(runtime_paths_with_schema):
    from unittest.mock import AsyncMock

    path = runtime_paths_with_schema.memory_db_path
    lookup = AsyncMock(return_value=set())
    memory = SimpleNamespace(
        memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0,
        l2=SimpleNamespace(db_path=str(path), active_correction_evidence_event_ids=lookup),
    )
    governance = SourceReadGovernance(memory)
    async with sqlite_connection_async(path) as db:
        await db.execute("""INSERT INTO memory_forget_operations
            (operation_id, selector_kind, selector_hash, selector_json, reason, status, phase, created_at, updated_at)
            VALUES ('window', 'time_range', 'hash', '{}', 'user_forget', 'completed', 'completed', 200, 200)""")
        await db.execute("""INSERT INTO memory_time_range_forget_barriers
            (operation_id, target_id, selector_hash, range_start, range_end, delete_l1_events, reason, created_at)
            VALUES ('window', 'time:range', 'hash', 90, 110, 0, 'user_forget', 200)""")
        await db.commit()
    boundary = await governance.capture()
    rows = [EvidenceRead("chat", "", t, (str(t),)) for t in (40, 140)]
    assert await governance.all_visible(boundary, rows)
    for occurred_at in (90, 110, None, float("nan"), float("inf")):
        other = replace(rows[0], occurred_at=occurred_at, historical=True)
        assert not await governance.all_visible(boundary, [*rows, other])

    async def clear(_ids):
        async with sqlite_connection_async(path) as db:
            await advance_memory_clear_generation(db, updated_at=100)
            await db.commit()
        return set()

    lookup.side_effect = clear
    assert not await governance.all_visible(boundary, rows)
    fresh = await governance.capture()
    lookup.side_effect = None
    assert not await governance.all_visible(fresh, rows)
    assert await governance.all_visible(fresh, [rows[1]])


@pytest.mark.asyncio
async def test_no_batch_can_mix_in_a_withdrawn_identity_or_revision(runtime_paths_with_schema):
    from magi.memory.source_event_governance import source_revision_identity

    path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(memory_db_path=str(path), memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    active = EvidenceRead("mail", "source:" + "a" * 64, 100, (), source_version="v2")
    removed = replace(active, source_item_id="source:" + "b" * 64)
    async with sqlite_connection_async(path) as db:
        await tombstone_source_event_ids(
            db, event_ids=[
                removed.source_item_id, source_revision_identity(active.source_item_id, "v1"), "forgotten",
            ], reason="withdrawn", created_at=200,
        )
        await db.commit()
    boundary = await governance.capture()
    assert await governance.all_visible(boundary, [active])
    for other in [removed, replace(active, source_version="v1"), replace(active, event_ids=("forgotten",))]:
        assert not await governance.all_visible(boundary, [active, replace(other, historical=True)])


@pytest.mark.asyncio
async def test_read_union_preserves_earlier_dependencies_while_a_check_is_in_flight(runtime_paths_with_schema):
    from unittest.mock import AsyncMock

    from magi.memory.source_read_governance import ReadDependencies

    path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    boundary = await governance.capture()
    checks = ReadDependencies()
    past = EvidenceRead("mail", "", 100, ("earlier",), historical=True)
    later = EvidenceRead("mail", "", 200, ("later",))
    checks.include(governance, boundary, [past], {})

    async def check(_, reads, *, derived):
        checks.include(governance, boundary, [later], {})
        return later not in reads

    governance.all_visible = AsyncMock(side_effect=check)
    with pytest.raises(RuntimeError):
        await checks.recheck()
    assert set(governance.all_visible.await_args.args[1]) == {past, later}


@pytest.mark.asyncio
async def test_derived_answer_rechecks_withdrawals_without_projecting_raw_lineage(runtime_paths_with_schema):
    from magi.memory.source_read_governance import ReadDependencies

    path = runtime_paths_with_schema.memory_db_path
    memory = SimpleNamespace(memory_db_path=path, memory_operation_guard=guard, memory_operation_epoch=lambda: 0)
    governance = SourceReadGovernance(memory)
    boundary = await governance.capture()
    checks = ReadDependencies()
    checks.include(governance, boundary, [], {}, derived=True)
    await checks.recheck()
    async with sqlite_connection_async(path) as db:
        await tombstone_source_event_ids(db, event_ids=["private-source"], reason="user_forget", created_at=100)
        await db.commit()
    with pytest.raises(RuntimeError):
        await checks.recheck()
