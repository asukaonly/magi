"""Stream owner-authorized originals with a fixed high-water mark."""
from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass, replace
import json

from ..core.persistence_errors import PersistenceUnavailableError
from .archives.ports import ArchiveGovernanceUnavailable
from .history_governance import SearchVisibility, govern_batch, governed_history, search_visibility
from .hybrid_retrieval.retained_scope import current_retained_scope
from .l1.ports import EventHistoryQuery, LocalHistoryEvent, LocalHistoryReader
from .l2.experiences.organization import OrganizationStore
from .personal_history import Event, HistoryChanged, PersonalHistory, _key, _matches
from .retrieval_budget import DEFAULT_BUDGET

# Provider pages stay within the SDK contract. These are work units, never search cutoffs.
_PAGE_SIZE = 100
_BATCH_SIZE = 1000
_BATCH_CHUNKS = 2048


def _payload_bytes(event: Event) -> int:
    """Estimate original text and metadata independently of vector working space."""
    if isinstance(event, LocalHistoryEvent):
        return event.payload_bytes
    size = len(event["content"].encode())
    metadata = event.get("metadata_json")
    if metadata:
        size += len(json.dumps(metadata, ensure_ascii=False).encode())
    return size


@dataclass
class HistoryScan:
    history: PersonalHistory
    scope: EventHistoryQuery
    archived: bool
    store: OrganizationStore | None
    partial: bool = False
    generation: int | None = None
    archive_revision: bytes | None = None
    visibility: SearchVisibility | None = None
    reader: LocalHistoryReader | None = None
    revisions: tuple[int, int] | None = None
    vector_revision: tuple[object, ...] | None = None
    retained: bool = False

    async def pin_discovery(self) -> None:
        """Pin the feedback fence before inspecting event or archive membership."""
        self.visibility = await search_visibility(self.history.memory, self.store)
        if current_retained_scope() is None:
            self.reader = self.history.memory.l1.local_history_reader()
            if self.reader is not None:
                self.revisions = await self.reader.history_revisions()
        await self.pin()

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
            except (AttributeError, OSError, ArchiveGovernanceUnavailable, PersistenceUnavailableError):
                self.partial = True

    async def verify(self) -> None:
        if self.reader is not None and self.revisions is not None:
            if self.reader is not self.history.memory.l1.local_history_reader():
                raise HistoryChanged
            if self.revisions[1] != (await self.reader.history_revisions())[1]:
                raise HistoryChanged
        if self.visibility is not None and self.visibility != await search_visibility(self.history.memory, self.store):
            raise HistoryChanged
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
        full_records = current_retained_scope() is not None
        while True:
            rows, more = await l1.scan_history_batch(page, full_records=full_records)
            yield [row for row in rows if self.history.allowed(row) and _matches(row, page)]
            if not more:
                break
            key = _key(rows[-1])
            if page.seek and (key >= page.seek if page.direction == "before" else key <= page.seek):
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
                    self.retained = True
                    yield row
                if len(rows) < page.limit:
                    return
                key = _key(rows[-1])
                if page.seek and key >= page.seek:
                    raise HistoryChanged
                page = replace(page, seek=key)
        except (OSError, ArchiveGovernanceUnavailable, PersistenceUnavailableError):
            self.partial = True

    async def overview_rows(self, *, include_active: bool) -> AsyncIterator[Event]:
        """Stream governed counts, leaving corrected records eligible for the date grid."""
        if self.generation is None:
            return
        if include_active:
            async for page in self._active():
                for row in await governed_history(self.history.memory, page):
                    yield row
        async for row in self._saved():
            yield row

    async def _pages(self, saved: AsyncIterator[Event] | None) -> AsyncIterator[list[Event]]:
        """Merge by occurrence without reopening archives for each active page."""
        if self.generation is None:
            return
        if saved is None:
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
        rows = await govern_batch(self.history.memory, rows, self.visibility)
        if self.visibility is None or self.visibility.corrections:
            rows = [row for row in rows if row["correction_status"] == "uncorrected"]
        if self.store and (self.visibility is None or self.visibility.omissions):
            omitted = await self.store.omitted_previews([row["event_id"] for row in rows], calendar=False)
            rows = [row for row in rows if row["event_id"] == anchor or row["event_id"] not in omitted]
        return rows

    async def batches(
        self, anchor: str | None = None, *, saved: AsyncIterator[Event] | None = None,
    ) -> AsyncGenerator[list[Event], None]:
        """Drop ineligible rows before scoring and release each work unit after use."""
        pending: list[Event] = []
        chunks = size = 0
        try:
            async for page in self._pages(saved):
                for row in page:
                    count = row.get("embedding_chunk_count") or 1
                    payload = _payload_bytes(row)
                    if pending and (
                        len(pending) >= _BATCH_SIZE or chunks + count > _BATCH_CHUNKS
                        or size + payload > DEFAULT_BUDGET.max_batch_bytes
                    ):
                        if visible := await self._allowed(pending, anchor):
                            yield visible
                        pending, chunks, size = [], 0, 0
                    pending.append(row)
                    chunks += count
                    size += payload
        except (NotImplementedError, PersistenceUnavailableError):
            self.partial = True
        if pending and (visible := await self._allowed(pending, anchor)):
            yield visible
