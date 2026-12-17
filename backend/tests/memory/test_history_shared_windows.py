"""Verify the shared projection against independent authority and cancellation paths."""
from __future__ import annotations

import asyncio
from threading import Event
from unittest.mock import AsyncMock
import zlib

import pytest

from magi.config.memory_models import MemorySettings
from magi.memory.history_blocks import SearchBlock, StoredBlock
from magi.memory.history_discovery import discover
from magi.memory.history_index import HistoryIndex
from magi.memory.history_links import LinkBlock
from magi.memory.history_text import PackedText, TextSegment
from magi.memory.l1.embeddings.history_children import HistoryChildren
from magi.memory.personal_history import PersonalHistory

from .test_archive_semantic_recall import local as local
from .test_history_index import _WEEK, _add, _reference


@pytest.mark.parametrize("links_first", [True, False])
def test_packed_inputs_preserve_independent_labels_and_order(links_first, monkeypatch):
    rows = [
        dict(event_id=str(i), content=body, source=source, timestamp=i + .1, metadata_json=meta,
             correction_status="uncorrected")
        for i, (body, source, meta) in enumerate([
            ("\nÄß 京都", "chat", {}),
            ("\nÄß 京都", "chat", {}),
            ("a" * 500 + "💭", "chat", {}),
            ("song", "media", {"source_connection_id": "c", "title": "別のタイトル",
                               "projection": {"recall": {"kind": "track", "key": "a", "relation": "distinct"}}}),
            ("news", "chrome_history", {"title": "Chrome Browsing · 新闻 | 首頁", "source_connection_id": "p",
                                       "projection": {"recall": {"kind": "url", "key": "id", "scope": "s",
                                                                 "relation": "reading"}}}),
            ("one\ntwo", "manual_entry", {"title": "Note"}),
            ("a" * 50000, "chat", {}),
        ])
    ]
    children = HistoryChildren(b"\x01\x00" * len(rows), True)
    links = LinkBlock.project(rows, children)
    text = SearchBlock(TextSegment.build(rows), children, links.coverage)
    packed = StoredBlock.pack(rows, links if links_first else text, index_terms=False)
    assert packed.size < text.text.size_bytes
    assert packed.expand(False) == text
    assert packed.expand(False).coverage is packed.expand(True).coverage is links.coverage
    assert isinstance(packed.text, PackedText)
    with monkeypatch.context() as patch:
        def unexpected_expand(self):
            pytest.fail("Link reads should not need text postings")

        patch.setattr(PackedText, "expand", unexpected_expand)
        assert packed.expand(True) == links
        promoted = packed.indexed()
    assert promoted.expand(True) == links.indexed()
    assert promoted.expand(False) == text


@pytest.mark.parametrize("first", ["text", "links", "speed"])
async def test_one_projection_for_both_routes_and_idle_promotion(local, monkeypatch, first):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    config = MemorySettings(history_performance={"mode": "speed" if first == "speed" else "auto"})
    index = memory.history_index = HistoryIndex(config_getter=lambda: config)
    await _add(memory, "start", 1)
    await _add(memory, "other", 2 * _WEEK)
    params = [dict(query="京都"), dict(anchor_event_id="start")]
    if first == "links":
        params.reverse()
    expected = [await _reference(owner, include_archived=True, **item) for item in params]
    scan = AsyncMock(wraps=memory.l1.scan_history_batch)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    if first == "speed":
        assert await memory.history_preparation.prepare(owner)
    for item, result in zip(params, expected, strict=True):
        assert await discover(owner, include_archived=True, **item) == result
        assert scan.await_count == 2
    config.history_performance.mode = "speed"
    assert await memory.history_preparation.prepare(owner)
    assert scan.await_count == 2
    assert len(index._entries) == 2 and all(window.indexed for window in index._entries.values())


async def test_overlapping_searches_share_build_and_preempt_idle(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "start", 1)
    await _add(memory, "other", 2)
    entered, resume = asyncio.Event(), asyncio.Event()
    original = memory.l1.scan_history_batch

    async def pause(*args, **kwargs):
        entered.set()
        await resume.wait()
        return await original(*args, **kwargs)

    scan = AsyncMock(side_effect=pause)
    monkeypatch.setattr(memory.l1, "scan_history_batch", scan)
    search = asyncio.create_task(discover(owner, query="京都", include_archived=True))
    await asyncio.wait_for(entered.wait(), 5)
    try:
        assert not await memory.history_preparation.prepare(owner)
        related = asyncio.create_task(discover(owner, anchor_event_id="start", include_archived=True))
        await asyncio.sleep(.05)
    finally:
        resume.set()
    results = await asyncio.wait_for(asyncio.gather(search, related), 10)
    assert all(r["candidates"] for r in results)
    assert scan.await_count == 1
    assert not memory.history_index.busy


async def test_cancelled_compaction_cannot_leak_budget_or_publish(local, monkeypatch):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "start", 1)
    started, resume = Event(), Event()
    original = StoredBlock.pack

    def pause(*args, **kwargs):
        started.set()
        assert resume.wait(10)
        return original(*args, **kwargs)

    monkeypatch.setattr(StoredBlock, "pack", staticmethod(pause))
    index = memory.history_index
    task = asyncio.create_task(discover(owner, query="京都", include_archived=True))
    try:
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        index.clear()
        assert index._packing and not index.used
    finally:
        resume.set()
    await asyncio.gather(*index._packing)
    assert not index._packing and not index.used
    assert (await discover(owner, query="京都", include_archived=True))["candidates"]
    assert index.used


@pytest.mark.parametrize("anchor", [False, True])
async def test_failed_compression_only_disables_reuse(local, monkeypatch, anchor):
    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "start", 1)
    await _add(memory, "other", 2)
    request = {"anchor_event_id": "start"} if anchor else {"query": "京都"}

    def fail(*args, **kwargs):
        raise zlib.error("Compression unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(StoredBlock, "pack", staticmethod(fail))
        actual = await discover(owner, include_archived=True, **request)
    assert actual["candidates"] and not memory.history_index.used
    memory.history_index.clear()
    assert await discover(owner, include_archived=True, **request) == actual
    assert memory.history_index.used


@pytest.mark.parametrize("anchor", [False, True])
async def test_retained_scoring_failure_does_not_block_next_reader(local, monkeypatch, anchor):
    from magi.memory import history_discovery
    from magi.memory.history_link_vectors import AnchorVectors

    memory, *_ = local
    owner = PersonalHistory(memory, user_id="u1", client_id="local-owner")
    await _add(memory, "start", 1)
    await _add(memory, "other", 2)
    request = {"anchor_event_id": "start"} if anchor else {"query": "京都"}
    with monkeypatch.context() as patch:
        target, method = (AnchorVectors, "score") if anchor else (history_discovery, "_rank_block")
        patch.setattr(target, method, AsyncMock(side_effect=ValueError("scoring failed")))
        with pytest.raises(ValueError, match="scoring failed") as caught:
            await discover(owner, include_archived=True, **request)
    # Service logs may keep the entire failed stack alive during the retry.
    assert not memory.history_index.used
    retry = await asyncio.wait_for(discover(owner, include_archived=True, **request), 5)
    assert caught.traceback and retry["candidates"]
