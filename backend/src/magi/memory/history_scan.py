"""Stream owner-authorized originals with a fixed high-water mark."""
from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace

from ..core.persistence_errors import PersistenceUnavailableError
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

    async def _pages(self) -> AsyncIterator[list[Event]]:
        if self.archived:
            # The reader owns the archive catalogue fence and active-copy masking.
            token = None
            while True:
                rows, token, missing = await self.history.page(
                    start=self.scope.start, end=self.scope.end, source_type=self.scope.source_type,
                    source_connection_id=self.scope.source_connection_id, limit=_PAGE_SIZE,
                    cursor=token, include_archived=True,
                )
                self.partial |= missing
                yield rows
                if not token:
                    return

        l1 = self.history.memory.l1
        generation, watermark = await l1.history_watermark()
        if self.generation is None:
            self.generation = generation
            self.scope = replace(self.scope, watermark=watermark, limit=_PAGE_SIZE)
        if self.generation != generation:
            raise HistoryChanged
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
        if generation != (await l1.history_watermark())[0]:
            raise HistoryChanged

    async def _allowed(self, rows: list[Event], anchor: str | None) -> list[Event]:
        if not self.archived:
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
