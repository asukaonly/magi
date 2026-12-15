"""Optional provider-owned search operations for memory event sessions."""

from typing import Protocol

from ..storage_models.event_history import EventHistoryQuery
from ..storage_models.event_search import (
    EventChunkPage, EventChunkQuery, EventFacetPage, EventFacetQuery,
    EventHistoryBatch, EventLexicalPage, EventLexicalQuery,
)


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

    async def scan_event_history(self, scope: EventHistoryQuery) -> EventHistoryBatch:
        """Read an internal scan batch in occurrence order, independent of scope.limit."""
        ...
