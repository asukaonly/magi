"""Cooperative preparation of local ranking inputs. No query or encoder work."""
from __future__ import annotations

import asyncio
import contextvars
from contextlib import aclosing
import logging
import sqlite3
from typing import Any

from ..core.persistence_errors import PersistenceUnavailableError
from ..core.read_session import read_session
from ..identity import CANONICAL_LOCAL_USER
from .history_index import WINDOW_LIMIT, HistoryIndex, Segment, Window, build_window, windows
from .history_scan import HistoryScan
from .l1.ports import EventHistoryQuery
from .l2.experiences.organization import OrganizationStore
from .personal_history import HistoryChanged, PersonalHistory

logger = logging.getLogger(__name__)


class HistoryPreparation:
    """Warm only idle, changed windows, yielding the slot to foreground discovery."""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._through: tuple[Any, ...] | None = None

    def start(self, memory: Any) -> None:
        if self._task is None:
            # Do not inherit a request's retained scope or read-session resources.
            self._task = contextvars.Context().run(
                asyncio.create_task, self._run(memory), name="prepare-history-index",
            )

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._through = None

    async def _run(self, memory: Any) -> None:
        await asyncio.sleep(15)
        history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        while True:
            delay = 60
            try:
                if not await self.prepare(history):
                    delay = 5
            except HistoryChanged:
                delay = 5
            except (OSError, RuntimeError, ValueError, sqlite3.Error, PersistenceUnavailableError):
                logger.warning("History preparation deferred until the next maintenance pass")
            await asyncio.sleep(delay)

    async def prepare(self, history: PersonalHistory) -> bool:
        """Return false when interrupted. Committed windows survive a pause."""
        memory = history.memory
        if memory.memory_clear_in_progress() or memory.history_index.busy or memory.history_search_slots.locked():
            return False
        index: HistoryIndex = memory.history_index
        policy = index.configure()
        if not policy.prewarm:
            return True
        async with memory.memory_operation_guard(), memory.history_search_slots, read_session():
            path = getattr(memory.l2, "db_path", None)
            store = OrganizationStore(path, history.user_id) if path else None
            scan = HistoryScan(history, EventHistoryQuery(history.user_id, 0), False, store)
            await scan.pin_discovery()
            if scan.reader is None:
                return True
            index.bind(scan)
            stamp = (index.generation, scan.revisions, history.user_id, history.client_id)
            if self._through == (*stamp, index.evictions):
                return True
            plan = await windows(scan)
            if not plan:
                return not scan.partial
            index.prune(plan)
            remaining = index.limit
            for key in plan:
                if remaining < 512:
                    break
                async with index.builder(key):
                    if self._interrupted(index, stamp[0], memory):
                        return False
                    existing = index.get(key)
                    if existing is None:
                        stream = build_window(scan, index, key, remaining, index_terms=policy.prepare_relations)
                        async with aclosing(stream):
                            async for _ in stream:
                                if self._interrupted(index, stamp[0], memory):
                                    return False
                                await asyncio.sleep(.005)
                        existing = index.get(key)
                    elif policy.prepare_relations and not existing.indexed:
                        if not await self._promote(index, stamp[0], memory, key, existing, remaining):
                            return False
                        existing = index.get(key)
                    if existing is not None:
                        remaining -= existing.size
                    elif remaining < WINDOW_LIMIT:
                        break
            await scan.verify()
            if scan.partial:
                return False
            self._through = (*stamp, index.evictions)
            return True

    @staticmethod
    def _interrupted(index: HistoryIndex, generation: object, memory: Any) -> bool:
        index.configure()
        return index.busy or memory.memory_clear_in_progress() or index.generation is not generation

    async def _promote(
        self, index: HistoryIndex, generation: object, memory: Any,
        key: Window, segment: Segment, remaining: int,
    ) -> bool:
        """Add optional postings to complete labels without opening the event store again."""
        blocks = []
        size = 512
        for block in segment.blocks:
            indexed = await asyncio.to_thread(block.indexed)
            if self._interrupted(index, generation, memory):
                return False
            size += indexed.size
            if size > min(remaining, WINDOW_LIMIT):
                return True
            blocks.append(indexed)
        if index.get(key) is segment:
            index.publish(key, blocks, size)
        return True
