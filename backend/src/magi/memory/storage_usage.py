"""Physical footprint reporting, independent of storage layout and retrieval policy."""

from typing import Protocol

from pydantic import BaseModel, NonNegativeInt, PositiveInt


class StoragePages(BaseModel):
    """Disjoint subsets of database pages, already included in the file footprint."""

    vectors: NonNegativeInt
    full_text: NonNegativeInt
    other_indexes: NonNegativeInt
    reusable: NonNegativeInt


class SemanticInventory(BaseModel):
    """Physical L1 rows and estimated float32 bytes, independent of retrieval quality."""

    active_events: NonNegativeInt | None
    active_chunk_events: NonNegativeInt | None
    active_chunks: NonNegativeInt | None
    active_chunk_floor: NonNegativeInt | None
    archived_events: NonNegativeInt | None
    archived_vector_events: NonNegativeInt | None
    archived_chunks: NonNegativeInt | None
    dimension: PositiveInt | None
    estimated_vector_bytes: NonNegativeInt | None


class StorageBreakdown(BaseModel):
    """File lengths by ownership. Unknown categories are never represented as zero."""

    active: NonNegativeInt | None
    archives: NonNegativeInt | None
    resources: NonNegativeInt | None
    models: NonNegativeInt | None
    backups: NonNegativeInt | None
    active_pages: StoragePages | None
    archive_pages: StoragePages | None
    semantic: SemanticInventory | None


class MemoryStorageUsage(Protocol):
    async def measure_bytes(self) -> int | None:
        """Measure only the selected active databases for the overview."""
        ...

    async def breakdown(self, *, inspect_pages: bool) -> StorageBreakdown:
        """Inspect managed categories on request. Deep page analysis is opt-in."""
        ...
