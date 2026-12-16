"""Physical footprint reporting, independent of storage layout and retrieval policy."""

from typing import Protocol

from pydantic import BaseModel, NonNegativeInt


class StoragePages(BaseModel):
    """Disjoint subsets of database pages, already included in the file footprint."""

    vectors: NonNegativeInt
    full_text: NonNegativeInt
    other_indexes: NonNegativeInt
    reusable: NonNegativeInt


class StorageBreakdown(BaseModel):
    """File lengths by ownership. Unknown categories are never represented as zero."""

    active: NonNegativeInt | None
    archives: NonNegativeInt | None
    resources: NonNegativeInt | None
    models: NonNegativeInt | None
    backups: NonNegativeInt | None
    active_pages: StoragePages | None
    archive_pages: StoragePages | None


class MemoryStorageUsage(Protocol):
    async def measure_bytes(self) -> int | None:
        """Measure only the selected active databases for the overview."""
        ...

    async def breakdown(self, *, inspect_pages: bool) -> StorageBreakdown:
        """Inspect managed categories on request. Deep page analysis is opt-in."""
        ...
