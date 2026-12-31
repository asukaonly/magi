"""Optional provider-owned search operations for memory event sessions."""

from typing import Protocol, runtime_checkable

from ..storage_models.event_history import EventHistoryQuery
from ..storage_models.event_records import MemoryEventRecord
from ..storage_models.event_search import (
    EventChunkPage,
    EventChunkQuery,
    EventFacetPage,
    EventFacetQuery,
    EventHistoryBatch,
    EventLexicalPage,
    EventLexicalQuery,
    LocalHistoryEvent,
)


class LocalHistoryReader(Protocol):
    """In-process projection and change stamps bound to one live event session."""

    async def scan_history_inputs(self, scope: EventHistoryQuery) -> tuple[list[LocalHistoryEvent], bool]:
        """Return bounded checked rows and a continuation flag under one read snapshot."""
        ...

    async def history_revisions(self) -> tuple[int, int]: ...

    async def history_relation_revision(self) -> int: ...

    async def history_segment_revisions(self, scope: EventHistoryQuery) -> list[tuple[int, int]]: ...


@runtime_checkable
class LocalHistoryProvider(Protocol):
    """Optional direct reads within the host. External providers use the wire port."""

    def local_history_reader(self, session_id: str) -> LocalHistoryReader | None: ...


class EventSearchOperations(Protocol):
    """Offer scoped retrieval and honor owner bounds on the base overview read.

    Owner overviews apply the same owner, watermark and visibility checks as
    history pages. Return source-diverse previews with their importance scores.
    """

    async def bm25_in_scope(self, query: EventLexicalQuery) -> EventLexicalPage:
        """Return a page from the first matching stage at or after query.phase.

        An exhausted offset stays in its stage. Only offer a later stage if
        the requested strictness permits it.
        """
        ...

    async def search_chunk_parents(self, query: EventChunkQuery) -> EventChunkPage: ...

    async def scan_source_facets(self, query: EventFacetQuery) -> EventFacetPage:
        """Return matching active originals, strictly advancing until the position is absent."""
        ...

    async def query_import_context(
        self, *, session_id: str, user_id: str, session_seqs: list[int], message_keys: list[str],
    ) -> list[MemoryEventRecord]:
        """Read active imported chat turns for this owner and session matching either selector."""
        ...

    async def scan_event_history(self, scope: EventHistoryQuery) -> EventHistoryBatch:
        """Read an internal scan batch in occurrence order, independent of scope.limit."""
        ...
