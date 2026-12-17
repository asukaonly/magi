"""Bounded, storage-neutral L1 search values."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, NamedTuple, TypeAlias

from typing_extensions import TypedDict

from .event_history import EventHistoryQuery
from .event_records import MemoryEventRecord

SEARCH_PAGE_SIZE = 4096
LEXICAL_PHASES = 16
ChunkPosition: TypeAlias = tuple[float, int, int]
FacetPosition: TypeAlias = tuple[str, str, str, str]
FACET_PAGE_SIZE = 256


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
class EventFacetQuery:
    """Scan observations by (facet, normalized value, source, event ID) under one watermark."""

    scope: EventSearchScope
    facet_names: tuple[str, ...]
    normalized_text_values: tuple[str, ...]
    through: int
    after: FacetPosition | None = None

    def __post_init__(self) -> None:
        if self.through < 0 or not self.facet_names or not self.normalized_text_values:
            raise ValueError("Invalid facet selection")
        if self.after and (
            self.after[0] not in self.facet_names or self.after[1] not in self.normalized_text_values
        ):
            raise ValueError("Position outside the facet selection")


@dataclass(frozen=True, slots=True)
class EventFacetPage:
    """A bounded page of originals. Aliases can repeat an original across pages."""

    records: list[MemoryEventRecord]
    next_position: FacetPosition | None = None
    oversized: bool = False

    def __post_init__(self) -> None:
        if len(self.records) > FACET_PAGE_SIZE or (self.next_position and not self.records and not self.oversized):
            raise ValueError("Invalid facet page")


@dataclass(frozen=True, slots=True)
class EventLexicalQuery:
    """Select one explicit visibility contract before choosing any FTS phase."""

    text: str
    strict: bool
    limit: int
    offset: int = 0
    scope: EventSearchScope | None = None
    history: EventHistoryQuery | None = None
    phase: int = 0

    def __post_init__(self) -> None:
        if (self.scope is None) == (self.history is None):
            raise ValueError("Exactly one lexical scope is required")
        if not 1 <= self.limit <= SEARCH_PAGE_SIZE or self.offset < 0 or not 0 <= self.phase < LEXICAL_PHASES:
            raise ValueError("Invalid lexical page")


@dataclass(frozen=True, slots=True)
class EventLexicalPage:
    """Provider-owned matching stages, retried only after host authorization."""

    hits: list[tuple[str, float]]
    phase: int
    next_phase: int | None = None

    def __post_init__(self) -> None:
        if len(self.hits) > SEARCH_PAGE_SIZE or not 0 <= self.phase < LEXICAL_PHASES:
            raise ValueError("Invalid lexical result")
        if self.next_phase is not None and not self.phase < self.next_phase < LEXICAL_PHASES:
            raise ValueError("Lexical phase must advance")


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


HISTORY_SCAN_SIZE = 1000


class EventHistoryRow(NamedTuple):
    """Compact discovery input. Keep original metadata and withdrawal identities intact."""

    id: int
    event_id: str
    timestamp: float
    user_id: str
    event_type: str
    source: str
    source_item_id: str | None
    idempotency_key: str | None
    session_id: str | None
    turn_id: str | None
    content: str
    importance_score: float
    memory_domain: str
    l1_retrieval_scope: str
    metadata_json: dict[str, Any] | None
    embedding_chunk_count: int
    deleted_at: float | None


@dataclass(frozen=True, slots=True)
class EventHistoryBatch:
    """A work unit of ranked discovery, independent of the reader's display page."""

    rows: list[EventHistoryRow]
    more: bool

    def __post_init__(self) -> None:
        if len(self.rows) > HISTORY_SCAN_SIZE or (self.more and not self.rows):
            raise ValueError("Invalid event history batch")


class LocalHistoryEvent(dict[str, Any]):
    """Validated projection and read-local evidence, kept outside event fields."""

    __slots__ = ("payload_bytes", "single_parent")
    payload_bytes: int
    single_parent: str | None

    def __init__(self, row: EventHistoryRow, payload_bytes: int, visible_single: bool) -> None:
        """Count stored UTF-8 text and JSON. Bind a verified sole child to its parent."""
        super().__init__(zip(EventHistoryRow._fields, row, strict=True))
        self.payload_bytes = payload_bytes
        self.single_parent = row.event_id if visible_single and row.embedding_chunk_count == 1 else None
