"""Compare resource modes against the independently streamed direct-link path."""
from __future__ import annotations

import sqlite3
from unittest.mock import AsyncMock

import pytest

from magi.config.memory_models import MemorySettings
from magi.memory.history_discovery import discover
from magi.memory.history_index import HistoryIndex
from magi.memory.personal_history import HistoryChanged, PersonalHistory
from .test_archive_semantic_recall import local as local
from .test_history_index import _WEEK, _add, _reference


@pytest.mark.parametrize("settings", [{"mode": mode} for mode in ("economy", "auto", "speed")] + [{"cache_mib": 0}])
async def test_anchor_scope_ties_and_deletion_across_resource_modes(local, settings):
    memory, *_ = local
    config = MemorySettings(history_performance=settings)
    index = memory.history_index = HistoryIndex(config_getter=lambda: config)
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    paired = PersonalHistory(memory, user_id="u1", client_id="paired")
    await _add(memory, "origin", 1)
    for i in range(8):
        await _add(memory, f"e{i}", (i + 1) * _WEEK, local_only=i == 7)
    params = dict(anchor_event_id="origin", include_archived=True, limit=2)
    expected = await _reference(owner, **params)
    assert [row["event"]["event_id"] for row in expected["candidates"]] == ["e7", "e6"]
    assert await memory.history_preparation.prepare(owner)
    assert expected == await discover(owner, **params) == await discover(owner, **params)
    assert bool(index.used) == (settings.get("cache_mib") != 0)
    assert await discover(paired, **params) == await _reference(paired, **params) != expected
    index.clear()
    await memory.l1.mark_deleted("e7")
    assert await discover(owner, **params) == await _reference(owner, **params) != expected


async def test_sparse_selection_needs_full_coverage_at_current_revision(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "origin", 1)
    await _add(memory, "peer", 700)
    await _add(memory, "irrelevant", 1400, "Astronomy")
    params = dict(anchor_event_id="origin", include_archived=True)
    expected = await _reference(owner, **params)
    ordered = AsyncMock(wraps=memory.l1.score_visible_history_singles)
    monkeypatch.setattr(memory.l1, "score_visible_history_singles", ordered)
    assert expected == await discover(owner, **params)
    assert set(ordered.await_args.args[0]) == {"origin", "peer", "irrelevant"}
    assert expected == await discover(owner, **params)
    assert ordered.await_args.args[0] == ("peer",)
    with sqlite3.connect(memory.l1_db_path) as db:
        db.execute("DELETE FROM l1_event_chunks WHERE event_id='irrelevant'")
    after = await discover(owner, **params)
    assert after == await _reference(owner, **params)
    assert after["vectors"] == "partial"
    assert after["candidates"] == expected["candidates"]


async def test_vector_change_during_scoring_rejects_snapshot(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "origin", 1)
    await _add(memory, "peer", 2)
    current = await memory.l1.history_vector_revision()
    assert current
    monkeypatch.setattr(memory.l1, "history_vector_revision", AsyncMock(side_effect=[current, (*current, 1)]))
    with pytest.raises(HistoryChanged):
        await discover(owner, anchor_event_id="origin", include_archived=True)


@pytest.mark.parametrize("target", ["origin", "peer"])
async def test_missing_vectors_dont_remove_lexical_matches(local, target):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "origin", 1)
    await _add(memory, "peer", _WEEK)
    with sqlite3.connect(memory.l1_db_path) as db:
        db.execute("DELETE FROM l1_event_chunks WHERE event_id=?", (target,))
    params = dict(anchor_event_id="origin", include_archived=True)
    result = await discover(owner, **params)
    assert result == await _reference(owner, **params)
    assert result["vectors"] == "partial"
    assert result["candidates"][0]["reasons"] == ["terms"]


@pytest.mark.parametrize("change", ["clear", "resize"])
@pytest.mark.parametrize("params", [{"query": "京都"}, {"anchor_event_id": "origin"}])
async def test_resource_change_during_scan_finishes_without_refilling(local, change, params, monkeypatch):
    from magi.memory import history_index

    memory, *_ = local
    config = MemorySettings()
    index = memory.history_index = HistoryIndex(config_getter=lambda: config)
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "origin", 1)
    await _add(memory, "peer", 2 * _WEEK)
    expected = await _reference(owner, **params, include_archived=True)
    prepare = history_index.prepare_block
    calls = 0

    async def resize_during_read(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = await prepare(*args, **kwargs)
        if calls == 1:
            if change == "clear":
                index.clear()
            else:
                config.history_performance.mode = "economy"
                assert index.limit == 32 * 1024**2
        return result

    monkeypatch.setattr(history_index, "prepare_block", resize_during_read)
    assert expected == await discover(owner, **params, include_archived=True)
    assert calls >= 2
    assert not index.used and not index.results._pages
    assert expected == await discover(owner, **params, include_archived=True)
    assert index.used


async def test_idle_work_observes_disable_without_foreground_query(local, monkeypatch):
    from magi.memory import history_index

    memory, *_ = local
    config = MemorySettings()
    index = memory.history_index = HistoryIndex(config_getter=lambda: config)
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    for i in range(3):
        await _add(memory, f"week-{i}", i * _WEEK + 1)
    prepare = history_index.prepare_block
    calls = 0

    async def disable(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            config.history_performance.cache_mib = 0
        return await prepare(*args, **kwargs)

    monkeypatch.setattr(history_index, "prepare_block", disable)
    assert not await memory.history_preparation.prepare(owner)
    assert calls == 2
    assert not index._entries
    assert await memory.history_preparation.prepare(owner)
    assert calls == 2
