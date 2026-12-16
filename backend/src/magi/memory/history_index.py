"""Bounded, rebuildable ranking inputs for one store. No persisted duplicate text."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
import sqlite3
from typing import Any

from ..core.persistence_errors import PersistenceUnavailableError
from .history_links import LinkBlock, PackedLinks
from .history_policy import HistoryPolicy
from .history_scan import HistoryScan
from .history_results import HistoryResults
from .history_text import PackedText, TextSegment
from .l1.embeddings.history_children import HistoryChildren
from .personal_history import Event


@dataclass(frozen=True, slots=True)
class SearchBlock:
    text: TextSegment
    children: HistoryChildren

    @property
    def size(self) -> int:
        return self.text.size_bytes + len(self.children.counts) + 256


@dataclass(frozen=True, slots=True)
class Window:
    start: float
    end: float | None
    revision: int
    owner: str
    device: str
    source: str | None
    connection: str | None
    links: bool = False


@dataclass(frozen=True, slots=True)
class _PackedBlock:
    text: PackedText
    children: HistoryChildren

    @property
    def size(self) -> int:
        return self.text.size_bytes + len(self.children.counts) + 256

    def expand(self) -> SearchBlock:
        return SearchBlock(self.text.expand(), self.children)


_StoredBlock = SearchBlock | _PackedBlock | PackedLinks
_LiveBlock = SearchBlock | LinkBlock


async def _store(block: _LiveBlock) -> _StoredBlock:
    if isinstance(block, LinkBlock):
        return await asyncio.to_thread(block.pack)
    # Keep small inputs and already compact repeated visits directly accessible.
    if block.size < max(16 * 1024, 128 * len(block.text.keys)):
        return block
    packed = _PackedBlock(await asyncio.to_thread(PackedText.pack, block.text), block.children)
    return packed if packed.size < block.size else block


@dataclass(frozen=True, slots=True)
class Segment:
    blocks: tuple[_StoredBlock, ...]
    size: int


WINDOW_LIMIT = 16 * 1024**2


class HistoryIndex:
    """Only complete windows are reusable. On eviction a query streams the original scope."""

    def __init__(
        self, max_bytes: int = 160 * 1024**2, *, config_getter: Callable[[], Any] | None = None,
    ) -> None:
        self._config = config_getter
        self._policy = HistoryPolicy(max_bytes, max_bytes > 0)
        self.results = HistoryResults(enabled=max_bytes > 0)
        self._used = 0
        self.generation = object()
        self._reader: object | None = None
        self._epoch: tuple[Any, ...] = ()
        self.evictions = 0
        self._entries: OrderedDict[Window, Segment] = OrderedDict()

    def configure(self) -> HistoryPolicy:
        """Read live preferences at request, idle-work and statistics boundaries."""
        if self._config is not None:
            policy = HistoryPolicy.resolve(self._config())
            if self._policy != policy:
                self.limit = policy.cache_bytes
                self._policy = policy
        return self._policy

    @property
    def limit(self) -> int:
        return self.configure().cache_bytes

    @limit.setter
    def limit(self, value: int) -> None:
        """Resize a manually budgeted index without losing its newest prefix."""
        self._policy = replace(self._policy, cache_bytes=value)
        self.generation = object()
        self.results = HistoryResults(enabled=value > 0)
        while self._entries and self._used > value:
            self._used -= self._entries.popitem(last=False)[1].size
            self.evictions += 1

    @property
    def used(self) -> int:
        self.configure()
        return self._used

    def clear(self) -> None:
        self.generation = object()
        self.results = HistoryResults(enabled=self._policy.cache_bytes > 0)
        self._reader = None
        self._epoch = ()
        self._entries.clear()
        self._used = 0

    def bind(self, scan: HistoryScan) -> None:
        self.configure()
        epoch = (scan.generation, scan.visibility, scan.history.memory.memory_operation_epoch())
        if self._reader is not scan.reader or self._epoch != epoch:
            self.clear()
            self._reader, self._epoch = scan.reader, epoch

    def prune(self, plan: list[Window]) -> None:
        """Drop superseded projections in the current interval, including removed weeks."""
        if not plan:
            return
        first, last = plan[-1].start, plan[0].end
        stamps = {w.start: w.revision for w in plan}
        for key in list(self._entries):
            if key.start >= first and (last is None or key.start < last) and stamps.get(key.start) != key.revision:
                self._used -= self._entries.pop(key).size
                self.evictions += 1

    def get(self, key: Window) -> Segment | None:
        entry = self._entries.get(key)
        if entry is not None:
            self._entries.move_to_end(key)
        return entry

    def publish(self, key: Window, blocks: list[_StoredBlock], size: int) -> None:
        if size > self._policy.cache_bytes:
            return
        previous = self._entries.pop(key, None)
        if previous:
            self._used -= previous.size
        while self._used + size > self._policy.cache_bytes:
            self._used -= self._entries.popitem(last=False)[1].size
            self.evictions += 1
        self._entries[key] = Segment(tuple(blocks), size)
        self._used += size


async def windows(scan: HistoryScan) -> list[Window]:
    """Plan by catalogue boundaries, including the two exact partial date edges."""
    if scan.reader is None or scan.partial:
        return []
    query = scan.scope
    stamps = await scan.reader.history_segment_revisions(query)
    if scan.revisions != await scan.reader.history_revisions():
        return []
    end = query.end
    result = []
    for start, revision in stamps:
        lower = max(query.start, start) if query.start is not None else start
        result.append(Window(
            lower, end, revision, query.user_id, scan.history.client_id,
            query.source_type, query.source_connection_id,
        ))
        end = start
    return result


async def prepare_block(l1: Any, rows: list[Event], *, links: bool = False) -> _LiveBlock | None:
    try:
        children = await HistoryChildren.prepare(l1, rows)
    except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
        return None
    if children is None:
        return None
    if links:
        return await asyncio.to_thread(LinkBlock.build, rows, children)
    return SearchBlock(await asyncio.to_thread(TextSegment.build, rows), children)


async def build_window(
    scan: HistoryScan, index: HistoryIndex, key: Window, remaining: int,
) -> AsyncIterator[_LiveBlock | list[Event]]:
    """Stream an uncached delta immediately. Never publish a cancelled or partial read."""
    child = replace(scan, scope=replace(scan.scope, start=key.start, end=key.end), archive_revision=None)
    generation = index.generation
    size = 512
    blocks: list[_StoredBlock] = []
    complete = True
    async for rows in child.batches():
        block = await prepare_block(scan.history.memory.l1, rows, links=key.links)
        if block is None:
            complete = False
            yield rows
            continue
        if complete and remaining >= size:
            stored = await _store(block)
            size += stored.size
            if size <= min(remaining, WINDOW_LIMIT):
                blocks.append(stored)
            else:
                blocks.clear()
                complete = False
        else:
            complete = False
        yield block
    scan.partial |= child.partial
    if (complete and not child.partial and index.generation is generation
            and not scan.history.memory.memory_clear_in_progress()):
        index.publish(key, blocks, size)


class _ArchiveStream:
    """Consume archived rows once, including retained-only gaps between active windows."""

    def __init__(self, scan: HistoryScan) -> None:
        self.rows = scan._saved()
        self.head: Event | None = None

    async def through(self, lower: float | None) -> AsyncIterator[Event]:
        while self.head is not None and (lower is None or self.head["timestamp"] >= lower):
            yield self.head
            self.head = await anext(self.rows, None)


async def history_blocks(scan: HistoryScan, *, links: bool) -> AsyncIterator[_LiveBlock | list[Event]]:
    """Combine exact live deltas, complete indexed windows and retained originals in order."""
    index: HistoryIndex = scan.history.memory.history_index
    if scan.reader is not None:
        index.bind(scan)
    generation = index.generation
    plan = await windows(scan)
    if not plan:
        async for rows in scan.batches():
            yield rows
        return
    if generation is index.generation:
        index.prune(plan)
    # Protect the newest prefix from cyclic eviction when the full scope exceeds RAM.
    remaining = index.limit
    saved = _ArchiveStream(scan)
    saved.head = await anext(saved.rows, None)
    detached = False
    for window in plan:
        if not detached and generation is not index.generation:
            # A cache resize or clear is independent of authority. Validate the
            # snapshot, then finish without consuming or refilling the new cache.
            await scan.verify()
            detached = True
            remaining = 0
        key = replace(window, links=links)
        if saved.head and saved.head["timestamp"] >= key.start:
            # The active copy can shadow a retained ID even outside the window.
            # Use the existing owner merge for every interval that contains archives.
            child = replace(scan, scope=replace(scan.scope, start=key.start, end=key.end))
            async for rows in child.batches(saved=saved.through(key.start)):
                yield rows
            scan.partial |= child.partial
            continue
        segment = None if detached else index.get(key)
        if segment is not None:
            remaining -= segment.size
            for block in segment.blocks:
                yield await asyncio.to_thread(block.expand) if isinstance(block, (_PackedBlock, PackedLinks)) else block
        else:
            async for item in build_window(scan, index, key, remaining):
                yield item
            if not detached and (installed := index.get(key)) is not None:
                remaining -= installed.size
    if saved.head:
        tail = replace(scan, scope=replace(scan.scope, end=plan[-1].start))
        async for rows in tail.batches(saved=saved.through(None)):
            yield rows
        scan.partial |= tail.partial


async def search_blocks(scan: HistoryScan) -> AsyncIterator[SearchBlock | list[Event]]:
    async for block in history_blocks(scan, links=False):
        assert not isinstance(block, LinkBlock)
        yield block


async def link_blocks(scan: HistoryScan) -> AsyncIterator[LinkBlock | list[Event]]:
    async for block in history_blocks(scan, links=True):
        assert not isinstance(block, SearchBlock)
        yield block
