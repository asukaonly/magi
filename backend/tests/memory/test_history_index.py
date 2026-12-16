"""Exercise incremental, explicitly scoped discovery against the streaming reference."""
from __future__ import annotations

from dataclasses import replace
import sqlite3
import time
from unittest.mock import AsyncMock

import pytest

from magi.memory.history_discovery import discover
from magi.memory.history_index import HistoryIndex
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.personal_history import PersonalHistory
from .test_archive_semantic_recall import local as local
from .test_durable_forgetting import _event

_WEEK = 604800


async def _add(memory, key, stamp, text="京都 bluebirds", **metadata):
    await memory.l1.store(replace(
        _event(key, timestamp=stamp, content=text, session_id=key, turn_id=key), metadata_json=metadata,
    ))


async def _reference(history, **kw):
    with bind_retained_scope(RetainedSourceScope(("reference",), lambda row: True)):
        return await discover(history, **kw)


async def test_reuse_keeps_scope_device_source_and_occurrence_order(local, monkeypatch):
    memory, *_ = local
    await _add(memory, "a", 1, local_only=True, source_connection_id="p1")
    await _add(memory, "b", _WEEK, source_connection_id="p1")
    await _add(memory, "c", 2*_WEEK, source_connection_id="p2")
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    paired = PersonalHistory(memory, user_id="u1", client_id="paired")
    params = dict(query="京都", include_archived=True)
    expected = await _reference(owner, **params)
    assert await discover(owner, **params) == expected
    assert memory.history_index.used
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    assert await discover(owner, **params) == expected
    scan.assert_not_called()
    assert [c["event"]["event_id"] for c in (await discover(paired, **params))["candidates"]] == ["c", "b"]
    for options in ({"start": 1.01, "end": 2*_WEEK}, {"source_connection_id":"p1"}, {"source_type":"elsewhere"}):
        assert await discover(owner, **params, **options) == await _reference(owner, **params, **options)
    with bind_retained_scope(RetainedSourceScope(("deny",), lambda row: False)):
        assert not (await discover(owner, **params))["candidates"]


async def test_dirty_week_is_replaced_and_removed_record_cannot_reappear(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    for i in range(4):
        await _add(memory, f"e{i}", i*_WEEK+1)
    await discover(owner, query="京都", include_archived=True)
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    await _add(memory, "late", _WEEK+1)
    result = await discover(owner, query="京都", include_archived=True)
    assert scan.await_count == 1
    assert result == await _reference(owner, query="京都", include_archived=True)
    with sqlite3.connect(memory.l1_db_path) as db:
        db.execute("UPDATE fact_events SET content='other' WHERE event_id='late'")
    await memory.l1.mark_deleted("e2")
    again = await discover(owner, query="京都", include_archived=True)
    assert again == await _reference(owner, query="京都", include_archived=True)
    assert all(c["event"]["event_id"] not in {"late","e2"} for c in again["candidates"])
    with sqlite3.connect(memory.memory_db_path) as db:
        db.execute("INSERT INTO memory_source_event_tombstones VALUES('e0','test',10)")
    assert "e0" not in {c["event"]["event_id"] for c in (await discover(owner, query="京都"))["candidates"]}


async def test_small_cache_keeps_newest_prefix_instead_of_cyclic_eviction(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    for i in range(4):
        await _add(memory, f"e{i}", i*_WEEK+1)
    result = await discover(owner, query="京都", include_archived=True)
    memory.history_index = HistoryIndex(memory.history_index.used // 2)
    assert result == await discover(owner, query="京都", include_archived=True)
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    assert result == await discover(owner, query="京都", include_archived=True, limit=100)
    assert scan.await_count == 2
    assert 0 < memory.history_index.used <= memory.history_index.limit


async def test_merge_retained_only_gaps_and_tail_at_unchanged_scope(local):
    memory, old, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    for i in (2, 3, 6):
        await _add(memory, f"e{i}", i*_WEEK+1)
    await discover(owner, query="京都", include_archived=True)
    await memory._archive_l1_events([
        {**old, "event_id": f"cold{i}", "timestamp": i*_WEEK+1, "content": "京都 bluebirds"}
        for i in (1, 3, 5, 8)
    ], archived_at=time.time())
    params = dict(query="京都", include_archived=True)
    page = await discover(owner, **params)
    assert page == await _reference(owner, **params)
    assert {c["event"]["event_id"] for c in page["candidates"]} == {
        "cold1", "cold3", "cold5", "cold8", "e2", "e3", "e6",
    }


async def test_partial_window_is_not_installed(local, monkeypatch):
    from magi.core.persistence_errors import PersistenceUnavailableError

    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "target", 1)
    with monkeypatch.context() as patch:
        patch.setattr(memory.l1, "scan_history_batch", AsyncMock(side_effect=PersistenceUnavailableError("failed")))
        assert (await discover(owner, query="京都", include_archived=True))["coverage"] == "partial"
    assert not memory.history_index.used
    assert (await discover(owner, query="京都", include_archived=True))["candidates"]


async def test_restriction_change_while_building_cannot_poison_a_new_read(local, monkeypatch):
    import asyncio
    from magi.memory import history_index
    from magi.memory.personal_history import HistoryChanged

    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "keep", 1)
    await _add(memory, "restore", 2)
    with sqlite3.connect(memory.memory_db_path) as db:
        db.execute("INSERT INTO memory_source_event_tombstones VALUES('restore','test',10)")
    started, resume = asyncio.Event(), asyncio.Event()
    prepare = history_index.prepare_block

    async def delay(l1, rows, **kwargs):
        result = await prepare(l1, rows, **kwargs)
        if not started.is_set():
            started.set()
            await resume.wait()
        return result

    monkeypatch.setattr(history_index, "prepare_block", delay)
    paused = asyncio.create_task(discover(owner, query="京都", include_archived=True))
    try:
        await asyncio.wait_for(started.wait(), 5)
        with sqlite3.connect(memory.memory_db_path) as db:
            db.execute("DELETE FROM memory_source_event_tombstones")
        current = await discover(owner, query="京都", include_archived=True)
        assert len(current["candidates"]) == 2
    finally:
        resume.set()
    with pytest.raises(HistoryChanged):
        await paused
    assert current == await discover(owner, query="京都", include_archived=True)


async def test_background_prepares_without_encoding_or_blocking_exact_new_tail(local, monkeypatch):
    memory, *_, emitted = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "a", 1)
    await _add(memory, "b", 2*_WEEK)
    emitted.clear()
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    assert await memory.history_preparation.prepare(owner)
    assert not emitted
    assert scan.await_count == 2
    scan.reset_mock()
    assert await memory.history_preparation.prepare(owner)
    assert len((await discover(owner, query="京都", include_archived=True))["candidates"]) == 2
    scan.assert_not_called()
    await _add(memory, "c", 2*_WEEK+1)
    assert len((await discover(owner, query="京都", include_archived=True))["candidates"]) == 3
    assert scan.await_count == 1
    memory.history_preparation.start(memory)
    await memory.history_preparation.stop()
    assert memory.history_preparation._task is None


async def test_verified_result_reuse_still_reopens_originals_and_honors_changes(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "target", 1)
    params = dict(query="京都", include_archived=True)
    expected = await discover(owner, **params)
    originals = AsyncMock(wraps=owner.originals)
    monkeypatch.setattr(owner, "originals", originals)
    score = AsyncMock(wraps=memory.l1.score_visible_history_singles)
    monkeypatch.setattr(memory.l1, "score_visible_history_singles", score)
    assert await discover(owner, **params) == expected
    score.assert_not_called()
    originals.assert_awaited_once()
    await _add(memory, "another", 2)
    assert len((await discover(owner, **params))["candidates"]) == 2
    assert score.await_count
    with sqlite3.connect(memory.memory_db_path) as db:
        db.execute("INSERT INTO memory_source_event_tombstones VALUES('target','test',1)")
    hits = (await discover(owner, **params))["candidates"]
    assert [hit["event"]["event_id"] for hit in hits] == ["another"]


async def test_removing_a_chunk_invalidates_in_flight_and_cached_scores(local, monkeypatch):
    from magi.memory.personal_history import HistoryChanged

    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "target", 1)
    params = dict(query="京都", include_archived=True)
    assert (await discover(owner, **params))["vectors"] == "available"
    original = owner.originals

    async def remove(*args, **kwargs):
        rows = await original(*args, **kwargs)
        with sqlite3.connect(memory.l1_db_path) as db:
            db.execute("DELETE FROM l1_event_chunks WHERE event_id='target'")
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(owner, "originals", remove)
        with pytest.raises(HistoryChanged):
            await discover(owner, **params)
    after = await discover(owner, **params)
    assert after["vectors"] == "unavailable"
    assert after["candidates"][0]["reasons"] == ["terms"]


async def test_preparation_skips_incomplete_week_and_rewarms_evicted_inputs(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "older", 1)
    await _add(memory, "gap", 2*_WEEK)
    with sqlite3.connect(memory.l1_db_path) as db:
        db.execute("DELETE FROM l1_event_chunks WHERE event_id='gap'")
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    worker = memory.history_preparation
    assert await worker.prepare(owner)
    assert scan.await_count == 2
    assert memory.history_index.used > 0
    assert await worker.prepare(owner)
    assert scan.await_count == 2
    memory.history_index.limit = memory.history_index.used
    await discover(owner, query="京都", start=.5, end=2, include_archived=True)
    assert memory.history_index.evictions > 0
    scan.reset_mock()
    assert await worker.prepare(owner)
    assert scan.await_count > 0
    after = await discover(owner, query="京都", include_archived=True)
    assert after == await _reference(owner, query="京都", include_archived=True)


async def test_large_text_is_reused_losslessly_for_new_queries(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "a", 1)
    with sqlite3.connect(memory.l1_db_path) as db:
        db.execute("UPDATE fact_events SET content=? WHERE event_id='a'", ("京都・音楽 " * 5000,))
    assert await memory.history_preparation.prepare(owner)
    assert 0 < memory.history_index.used < 16000
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    query = dict(query="音楽", include_archived=True)
    actual = await discover(owner, **query)
    scan.assert_not_called()
    assert actual["candidates"][0]["event"]["event_id"] == "a"
    assert actual == await _reference(owner, **query)


async def test_sparse_weeks_share_reads_and_whole_week_removal_invalidates(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    for i in range(10):
        await _add(memory, f"e{i}", i*_WEEK+1)
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    scope = dict(query="京都", include_archived=True, start=1, end=10*_WEEK)
    first = await discover(owner, **scope)
    assert scan.await_count == 1
    assert len(first["candidates"]) == 10
    await memory.l1.mark_deleted("e6")
    after = await discover(owner, **scope)
    assert scan.await_count == 2
    assert len(after["candidates"]) == 9
    assert after == await _reference(owner, **scope)
    clipped = {**scope, "start": 2, "end": 9*_WEEK+1}
    page = await discover(owner, **clipped)
    assert len(page["candidates"]) == 7
    assert page == await _reference(owner, **clipped)


@pytest.mark.parametrize("mode,mib,warm", [("economy", 32, False), ("auto", 160, True), ("speed", 384, True)])
async def test_capacity_is_not_a_recall_cutoff(local, mode, mib, warm):
    from magi.config.memory_models import MemorySettings

    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    config = MemorySettings(history_performance={"mode": mode})
    index = memory.history_index = HistoryIndex(config_getter=lambda: config)
    await _add(memory, "early", 5)
    await _add(memory, "recent", 100 * _WEEK)
    assert index.limit == mib * 1024**2
    assert await memory.history_preparation.prepare(owner)
    assert bool(index.used) == warm
    params = dict(query="京都", include_archived=True)
    page = await discover(owner, **params)
    assert page == await _reference(owner, **params)
    assert index.used
    previous = index.generation
    config.history_performance.cache_mib = 0
    config.history_performance.prewarm = True
    assert index.used == index.limit == 0
    assert previous is not index.generation
    assert await memory.history_preparation.prepare(owner)
    assert await discover(owner, **params) == page
    assert not index.used and not index.results._pages
    config.history_performance.cache_mib = 2
    assert await memory.history_preparation.prepare(owner)
    assert 0 < index.used <= 2 * 1024**2
    index.clear()
    assert not index.used
    assert await discover(owner, **params) == page
