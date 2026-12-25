"""Archive search and governance contracts independent of archive storage."""

from collections.abc import Callable
from typing import Any, Literal, Protocol

from magi_plugin_sdk.storage_models.event_history import EventHistoryQuery

from .vectors import RetainedVectorReader, RetainedVectors
from .progress import ArchiveScan
from .models import ArchiveEventFilter, ArchiveSearchResult


class ArchiveGovernanceUnavailable(RuntimeError):
    """The current governance snapshot could not authorize historical disclosure."""


class ArchiveSearchRepository(Protocol):
    async def is_empty(self) -> bool:
        """Return true only when no retained segment can contribute evidence."""
        ...

    async def history_revision(self) -> bytes: ...

    async def search(
        self,
        *,
        query: str = "",
        limit: int = 20,
        offset: int = 0,
        event_ids: tuple[str, ...] | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        layer: Literal["l1", "l3"] | None = None,
        source_filters: tuple[str, ...] | None = None,
        accept_l1: ArchiveEventFilter | None = None,
        match_l1_text: Callable[[str], bool] | None = None,
        scan: ArchiveScan | None = None,
        owner_history: EventHistoryQuery | None = None,
    ) -> ArchiveSearchResult: ...


class ArchiveWriter(Protocol):
    """Retention owns eligibility. The provider owns storage and publication."""

    async def write_events(
        self, events: list[dict[str, Any]], *, archived_at: float, vectors: RetainedVectors | None,
    ) -> None: ...
    async def verify_transfer(self, events: list[dict[str, Any]], *, archived_at: float) -> None: ...
    async def discard_partial_transfers(self, event_ids: list[str]) -> None: ...
    async def write_summaries(self, payloads: list[dict[str, Any]], *, archived_at: float) -> None: ...
    async def clear(self) -> None: ...
    async def close(self) -> None: ...


class ArchiveRepository(ArchiveSearchRepository, ArchiveWriter, RetainedVectorReader, Protocol):
    """The read and write sides always refer to the same selected store."""
