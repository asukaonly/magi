"""Optional provider-owned search operations for memory event sessions."""

from typing import Protocol

from ..storage_models.event_history import EventHistoryQuery
from ..storage_models.event_search import EventChunkPage, EventChunkQuery, EventHistoryBatch, EventLexicalQuery


class EventSearchOperations(Protocol):
    """Offer scoped retrieval and honor owner bounds on the base overview read.

    Owner overviews apply the same owner, watermark and visibility checks as
    history pages. Return source-diverse previews with their importance scores.
    """

    async def bm25_in_scope(self, query: EventLexicalQuery) -> list[tuple[str, float]]: ...

    async def search_chunk_parents(self, query: EventChunkQuery) -> EventChunkPage: ...

    async def scan_event_history(self, scope: EventHistoryQuery) -> EventHistoryBatch:
        """Read an internal scan batch in occurrence order, independent of scope.limit."""
        ...
