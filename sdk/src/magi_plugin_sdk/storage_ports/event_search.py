"""Optional provider-owned search operations for memory event sessions."""

from typing import Protocol

from ..storage_models.event_search import EventChunkPage, EventChunkQuery, EventLexicalQuery


class EventSearchOperations(Protocol):
    async def bm25_in_scope(self, query: EventLexicalQuery) -> list[tuple[str, float]]: ...

    async def search_chunk_parents(self, query: EventChunkQuery) -> EventChunkPage: ...
