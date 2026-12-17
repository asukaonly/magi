"""Bounded, rebuildable ranking inputs for one store. No persisted duplicate text."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, replace
import sqlite3
from typing import Any
from weakref import WeakValueDictionary
import zlib

from ..core.persistence_errors import PersistenceUnavailableError
from .history_blocks import LiveBlock, SearchBlock, StoredBlock
from .history_links import LinkBlock, PackedLinks
from .history_policy import HistoryPolicy
from .history_scan import HistoryScan, _payload_bytes
from .history_results import HistoryResults
from .history_text import TextSegment
from .l1.embeddings.history_children import HistoryChildren
from .personal_history import Event
from .retrieval_budget import DEFAULT_BUDGET


@dataclass(frozen=True, slots=True)
class Window:
    start: float
    end: float | None
    revision: int
    owner: str
    device: str
    source: str | None
    connection: str | None


@dataclass(frozen=True, slots=True)
class Segment:
    blocks: tuple[StoredBlock, ...]
    size: int

    @property
    def indexed(self) -> bool:
        return all(isinstance(block.labels, PackedLinks) for block in self.blocks)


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

        self._builders: WeakValueDictionary[tuple[object, Window], asyncio.Lock] = WeakValueDictionary()
        self._foreground = 0
        self._packing: dict[asyncio.Task[StoredBlock], int] = {}

    @asynccontextmanager
    async def foreground(self, slots: asyncio.Semaphore) -> AsyncIterator[None]:
        """Count waiting readers too, so the idle worker gives up its slot promptly."""
        self._foreground += 1
        try:
            async with slots:
                yield
        finally:
            self._foreground -= 1

    @property
    def busy(self) -> bool:
        return self._foreground > 0

    def builder(self, key: Window) -> asyncio.Lock:
        """Serialize only the same live projection, never two different revisions."""
        return self._builders.setdefault((self.generation, key), asyncio.Lock())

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
        self._trim()

    def _trim(self, incoming: int = 0) -> None:
        capacity = self._policy.cache_bytes - incoming - sum(self._packing.values())
        while self._entries and self._used > capacity:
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

    def compact(
        self, rows: list[Event], block: LiveBlock, remaining: int, *, index_terms: bool,
    ) -> asyncio.Task[StoredBlock] | None:
        """Reserve capacity before overlapping a compression job with scoring."""
        if len(self._packing) >= DEFAULT_BUDGET.concurrent_scans:
            return None
        charge = sum(_payload_bytes(row) for row in rows)
        if isinstance(block, SearchBlock):
            charge += block.text.size_bytes
        else:
            charge += sum(128 + len(r.key) + 4 * len(r.title) for r in block.records)
        if charge > remaining or sum(self._packing.values()) + charge > self._policy.cache_bytes:
            return None

        def release(task: asyncio.Task[StoredBlock]) -> None:
            self._packing.pop(task)
            if not task.cancelled():
                task.exception()

        job = asyncio.create_task(asyncio.to_thread(StoredBlock.pack, rows, block, index_terms=index_terms))
        self._packing[job] = charge
        self._trim()
        job.add_done_callback(release)
        return job

    def publish(self, key: Window, blocks: list[StoredBlock], size: int) -> None:
        if size + sum(self._packing.values()) > self._policy.cache_bytes:
            return
        previous = self._entries.pop(key, None)
        if previous:
            self._used -= previous.size
        self._trim(size)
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


async def prepare_block(l1: Any, rows: list[Event], *, links: bool = False) -> LiveBlock | None:
    try:
        children = await HistoryChildren.prepare(l1, rows)
    except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
        return None
    if children is None:
        return None
    if links:
        return await asyncio.to_thread(LinkBlock.project, rows, children)
    return SearchBlock(await asyncio.to_thread(TextSegment.build, rows), children)


async def build_window(
    scan: HistoryScan, index: HistoryIndex, key: Window, remaining: int, *,
    links: bool = False, index_terms: bool = False,
) -> AsyncGenerator[LiveBlock | list[Event], None]:
    """Stream first. Compact at most the batch currently being scored in each slot."""
    child = replace(scan, scope=replace(scan.scope, start=key.start, end=key.end), archive_revision=None)
    generation = index.generation
    size = 512
    blocks: list[StoredBlock] = []
    complete = remaining >= size
    async for rows in child.batches():
        block = await prepare_block(scan.history.memory.l1, rows, links=links)
        if block is None:
            blocks.clear()
            complete = False
            yield rows
            continue
        if not complete or generation is not index.generation:
            yield block
            continue
        # The worker borrows this live batch. There is no backlog of originals.
        pending = index.compact(rows, block, remaining, index_terms=index_terms)
        if pending is None:
            complete = False
            blocks.clear()
            yield block
            continue
        yield block
        # Cancellation never detaches the reservation from a still-running worker.
        try:
            stored = await asyncio.shield(pending)
        except (ValueError, OverflowError, zlib.error):
            # This batch has already been scored. Never reuse a partial window.
            blocks.clear()
            complete = False
            continue
        size += stored.size
        if size <= min(remaining, WINDOW_LIMIT):
            blocks.append(stored)
        else:
            blocks.clear()
            complete = False
    scan.partial |= child.partial
    index.configure()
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


async def history_blocks(scan: HistoryScan, *, links: bool) -> AsyncGenerator[LiveBlock | list[Event], None]:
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
    for key in plan:
        if not detached and generation is not index.generation:
            # A cache resize or clear is independent of authority. Validate the
            # snapshot, then finish without consuming or refilling the new cache.
            await scan.verify()
            detached = True
            remaining = 0
        if saved.head and saved.head["timestamp"] >= key.start:
            # The active copy can shadow a retained ID even outside the window.
            # Use the existing owner merge for every interval that contains archives.
            child = replace(scan, scope=replace(scan.scope, start=key.start, end=key.end))
            async for rows in child.batches(saved=saved.through(key.start)):
                yield rows
            scan.partial |= child.partial
            continue
        if detached or not index.limit:
            async for item in build_window(scan, index, key, 0, links=links):
                yield item
            continue
        segment = index.get(key)
        if segment is None:
            async with index.builder(key):
                if index.generation is not generation:
                    await scan.verify()
                    detached = True
                    remaining = 0
                segment = None if detached else index.get(key)
                if segment is None:
                    stream = build_window(scan, index, key, remaining, links=links)
                    async with aclosing(stream):
                        async for item in stream:
                            yield item
                    if not detached and (installed := index.get(key)) is not None:
                        remaining -= installed.size
                    continue
        remaining -= segment.size
        for block in segment.blocks:
            yield await asyncio.to_thread(block.expand, links)
    if saved.head:
        tail = replace(scan, scope=replace(scan.scope, end=plan[-1].start))
        async for rows in tail.batches(saved=saved.through(None)):
            yield rows
        scan.partial |= tail.partial


async def search_blocks(scan: HistoryScan) -> AsyncGenerator[SearchBlock | list[Event], None]:
    async with aclosing(history_blocks(scan, links=False)) as blocks:
        async for block in blocks:
            assert not isinstance(block, LinkBlock)
            yield block


async def link_blocks(scan: HistoryScan) -> AsyncGenerator[LinkBlock | list[Event], None]:
    async with aclosing(history_blocks(scan, links=True)) as blocks:
        async for block in blocks:
            assert not isinstance(block, SearchBlock)
            yield block
