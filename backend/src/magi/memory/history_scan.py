"""Stream owner-authorized originals with a fixed high-water mark."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

from ..core.persistence_errors import PersistenceUnavailableError
from .archives.ports import ArchiveGovernanceUnavailable
from .history_governance import governed_history
from .l1.ports import EventHistoryQuery
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, HistoryChanged, PersonalHistory, _key, _matches

# Provider pages stay within the SDK contract. These are work units, never search cutoffs.
_PAGE_SIZE = 100
_BATCH_SIZE = 1000
_BATCH_CHUNKS = 2048


@dataclass
class HistoryScan:
    history: PersonalHistory
    scope: EventHistoryQuery
    archived: bool
    store: OrganizationStore | None
    partial: bool = False
    generation: int | None = None
    archive_revision: bytes | None = None

    async def pin(self) -> None:
        """Use one snapshot boundary for lexical ranking and every vector pass."""
        try:
            self.generation, watermark = await self.history.memory.l1.history_watermark()
        except (NotImplementedError, PersistenceUnavailableError):
            self.partial = True
            return
        self.scope = replace(self.scope, watermark=watermark, limit=_PAGE_SIZE)
        if self.archived:
            try:
                self.archive_revision = await self.history.memory.archives.history_revision()
            except (AttributeError, OSError, ArchiveGovernanceUnavailable):
                self.partial = True

    async def verify(self) -> None:
        if self.generation is not None and self.generation != (await self.history.memory.l1.history_watermark())[0]:
            raise HistoryChanged
        if self.archive_revision is not None:
            try:
                if self.archive_revision != await self.history.memory.archives.history_revision():
                    raise HistoryChanged
            except (OSError, ArchiveGovernanceUnavailable) as exc:
                raise HistoryChanged from exc

    async def _active(self) -> AsyncIterator[list[Event]]:
        l1 = self.history.memory.l1
        page = self.scope
        while True:
            rows = await l1.query_event_history(page)
            yield [row for row in rows if self.history.allowed(row) and _matches(row, page)]
            if len(rows) < page.limit:
                break
            key = _key(rows[-1])
            if page.seek and key >= page.seek:
                raise HistoryChanged
            page = replace(page, seek=key)

    async def _saved(self) -> AsyncIterator[Event]:
        if self.archive_revision is None:
            return
        page = self.scope
        try:
            while True:
                rows, missing = await self.history._scan(page, archived=True)
                self.partial |= missing
                for row in rows:
                    yield row
                if len(rows) < page.limit:
                    return
                key = _key(rows[-1])
                if page.seek and key >= page.seek:
                    raise HistoryChanged
                page = replace(page, seek=key)
        except (OSError, ArchiveGovernanceUnavailable):
            self.partial = True

    async def _pages(self) -> AsyncIterator[list[Event]]:
        """Merge by occurrence without reopening archives for each active page."""
        if self.generation is None:
            return
        saved = self._saved()
        pending = await anext(saved, None)
        async for page in self._active():
            if not pending:
                yield page
                continue
            for row in page:
                while pending and _key(pending) > _key(row):
                    yield [pending]
                    pending = await anext(saved, None)
                yield [row]
        while pending:
            yield [pending]
            pending = await anext(saved, None)

    async def _allowed(self, rows: list[Event], anchor: str | None) -> list[Event]:
        rows = await governed_history(self.history.memory, rows)
        rows = [row for row in rows if row["correction_status"] == "uncorrected"]
        if self.store:
            omitted = await self.store.omitted_previews([row["event_id"] for row in rows], calendar=False)
            rows = [row for row in rows if row["event_id"] == anchor or row["event_id"] not in omitted]
        return rows

    async def batches(self, anchor: str | None = None) -> AsyncIterator[list[Event]]:
        """Drop ineligible rows before scoring and release each work unit after use."""
        pending: list[Event] = []
        chunks = 0
        try:
            async for page in self._pages():
                for row in page:
                    count = row.get("embedding_chunk_count") or 1
                    if pending and (len(pending) >= _BATCH_SIZE or chunks + count > _BATCH_CHUNKS):
                        if visible := await self._allowed(pending, anchor):
                            yield visible
                        pending, chunks = [], 0
                    pending.append(row)
                    chunks += count
        except (NotImplementedError, PersistenceUnavailableError):
            self.partial = True
        if pending and (visible := await self._allowed(pending, anchor)):
            yield visible
