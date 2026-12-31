"""Storage-neutral commands for the atomic L1 event boundary."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from magi_plugin_sdk.storage_models.event_history import EventHistoryQuery as EventHistoryQuery
from magi_plugin_sdk.storage_models.event_records import (
    EventEvidence as EventEvidence,
    EventAppend as EventAppend,
    EventAppendResult as EventAppendResult,
    EventDeletionPlan as EventDeletionPlan,
    EventVisibility as EventVisibility,
    MemoryEventRecord as MemoryEventRecord,
    EventQuery as EventQuery,
    EventEvidenceReference as EventEvidenceReference,
    EventSourceIdentity as EventSourceIdentity,
)

from magi_plugin_sdk.storage_models.event_search import (
    ChunkPosition as ChunkPosition,
    EventChunkPage as EventChunkPage,
    EventChunkQuery as EventChunkQuery,
    EventFacetPage as EventFacetPage,
    EventFacetQuery as EventFacetQuery,
    FacetPosition as FacetPosition,
    FACET_PAGE_SIZE as FACET_PAGE_SIZE,
    EventLexicalPage as EventLexicalPage,
    EventLexicalQuery as EventLexicalQuery,
    EventHistoryBatch as EventHistoryBatch,
    EventHistoryRow as EventHistoryRow,
    LocalHistoryEvent as LocalHistoryEvent,
    HISTORY_SCAN_SIZE as HISTORY_SCAN_SIZE,
    SEARCH_PAGE_SIZE as SEARCH_PAGE_SIZE,
)
from magi_plugin_sdk.storage_ports.event_search import (
    EventSearchOperations as EventSearchOperations, LocalHistoryReader as LocalHistoryReader,
)
from magi_plugin_sdk.storage_ports.events import EventBatchOperations, EventStorageOperations
from magi_plugin_sdk.storage_ports.event_retention import EventRetentionOperations as EventRetentionOperations


class MemoryEventRepository(EventStorageOperations, Protocol):
    """The memory domain consumes the selected session's event services."""


@runtime_checkable
class _BatchBinding(Protocol):
    @property
    def batch_writer(self) -> EventBatchOperations | None: ...


def event_batch_port(repository: MemoryEventRepository) -> EventBatchOperations | None:
    """Only opted-in storage sessions can accept a group of atomic writes."""
    return repository.batch_writer if isinstance(repository, _BatchBinding) else None


@runtime_checkable
class _RetentionBinding(Protocol):
    @property
    def retention(self) -> EventRetentionOperations | None: ...


def event_retention_port(repository: MemoryEventRepository) -> EventRetentionOperations | None:
    """Physical release is an independent, opt-in repository capability."""
    return repository.retention if isinstance(repository, _RetentionBinding) else None


@runtime_checkable
class _EventSearchBinding(Protocol):
    @property
    def scoped_search(self) -> EventSearchOperations | None: ...


def event_search_port(repository: MemoryEventRepository) -> EventSearchOperations | None:
    """Use only a declared query port. Base providers need no optional methods."""
    return repository.scoped_search if isinstance(repository, _EventSearchBinding) else None


@runtime_checkable
class _LocalHistoryBinding(Protocol):
    @property
    def local_history(self) -> LocalHistoryReader | None: ...


def local_history_port(repository: MemoryEventRepository) -> LocalHistoryReader | None:
    """Obtain a session-bound projection reader without assuming the database kind."""
    return repository.local_history if isinstance(repository, _LocalHistoryBinding) else None
