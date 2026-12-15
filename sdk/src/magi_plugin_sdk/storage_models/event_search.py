"""Bounded, storage-neutral L1 search values."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TypeAlias

from typing_extensions import TypedDict

from .event_history import EventHistoryQuery

SEARCH_PAGE_SIZE = 4096
ChunkPosition: TypeAlias = tuple[float, int, int]


class EventSearchScope(TypedDict):
    """Canonical L1 filters. Bounds are inclusive Unix timestamps."""

    session_id: str | None
    user_id: str | None
    event_types: list[str] | None
    source_filters: list[str] | None
    domain_filters: list[str] | None
    exclude_domain: str | None
    time_start: float | None
    time_end: float | None
    l1_retrieval_scopes: list[str] | None


@dataclass(frozen=True, slots=True)
class EventLexicalQuery:
    """Select one explicit visibility contract before choosing any FTS phase."""

    text: str
    strict: bool
    limit: int
    offset: int = 0
    scope: EventSearchScope | None = None
    history: EventHistoryQuery | None = None

    def __post_init__(self) -> None:
        if (self.scope is None) == (self.history is None):
            raise ValueError("Exactly one lexical scope is required")
        if not 1 <= self.limit <= SEARCH_PAGE_SIZE or self.offset < 0:
            raise ValueError("Invalid lexical page")


@dataclass(frozen=True, slots=True)
class EventChunkQuery:
    """Project current children in (occurrence, event sequence, child index) order.

    A short set of candidate IDs can be intersected with the same selection
    to check whether a vector index prefix proves the final result.
    """

    scope: EventSearchScope
    profile_id: str
    through: int
    after: ChunkPosition | None = None
    limit: int = SEARCH_PAGE_SIZE
    chunk_ids: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        if not self.profile_id or self.through < 0 or not 1 <= self.limit <= SEARCH_PAGE_SIZE:
            raise ValueError("Invalid event chunk projection")
        if self.after is not None:
            timestamp, sequence, index = self.after
            if not math.isfinite(timestamp) or sequence < 0 or sequence > self.through or index < 0:
                raise ValueError("Invalid event chunk position")
        if self.chunk_ids is not None and (self.after is not None or len(self.chunk_ids) > self.limit):
            raise ValueError("Candidate IDs must fit in one projection page")


@dataclass(frozen=True, slots=True)
class EventChunkPage:
    """A bounded mapping and the exclusive seek position for the next page."""

    parents: dict[str, str]
    next_position: ChunkPosition | None = None

    def __post_init__(self) -> None:
        if len(self.parents) > SEARCH_PAGE_SIZE or (not self.parents and self.next_position is not None):
            raise ValueError("Invalid event chunk page")
