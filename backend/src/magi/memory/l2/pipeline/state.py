"""Lifecycle, defaults, and runtime state setup for L2Pipeline."""

from __future__ import annotations

import asyncio
import time
from weakref import WeakValueDictionary
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from ....core.logger import get_logger
from ...event_contracts import MemoryEvent
from ...hybrid_retrieval.entity_semantic_builder import EntityScopedSemanticBuilder
from ...l1.event_store import L1EventStore
from ..corrections.cache_signals import projection_input_revision
from ..batching_policy import DEFAULT_L2_MAX_EVENTS_PER_BATCH
from ..entities.catalog import L2EntityCatalog
from ..extraction_profiles import ExtractionProfile, ExtractionProfileProvider, build_extraction_profile_registry
from ..llm_service import L2LLMService
from ..models import (
    L2FocalEntityRef,
    ReconciledTraitOutcome,
)
from ..promotion_counter import L2PromotionCounter
from ..store import L2CognitionStore
from .buffers import EntityReviewQueue, ExtractionQueue, SessionEntityBuffer
from .projection import ProjectionJobConsumer

logger = get_logger(__name__)

ENTITY_RESOLUTION_CACHE_LIMIT = 1024
DEFAULT_L2_EXTRACT_WORKER_COUNT = 5
DEFAULT_L2_BATCH_FLUSH_INTERVAL_SECONDS = 60
DEFAULT_L2_PROJECTION_CLAIM_LIMIT = (
    DEFAULT_L2_MAX_EVENTS_PER_BATCH * DEFAULT_L2_EXTRACT_WORKER_COUNT
)
DEFAULT_L2_PROJECTION_STALE_QUEUED_TIMEOUT_SECONDS = 1800.0
DEFAULT_L2_PROJECTION_STALE_RUNNING_TIMEOUT_SECONDS = 300.0
DEFAULT_L2_PROJECTION_HEARTBEAT_INTERVAL_SECONDS = 30.0


@dataclass(slots=True)
class L2PipelineStats:
    """Counters for the durable-projection L2 background pipeline."""

    started_at: float = field(default_factory=time.time)
    events_evaluated: int = 0
    events_eligible: int = 0
    events_model_admitted: int = 0
    claims_grounded: int = 0
    claims_rejected: int = 0
    eligibility_by_reason: dict[str, int] = field(default_factory=dict)
    materialization_by_action: dict[str, int] = field(default_factory=dict)
    degraded_by_stage: dict[str, int] = field(default_factory=dict)
    extract_duration_seconds: float = 0.0
    is_running: bool = False
    extract_enqueued: int = 0
    extract_active: int = 0
    extract_completed: int = 0
    extract_failed: int = 0
    extract_skipped: int = 0
    reconcile_enqueued: int = 0
    reconcile_active: int = 0
    reconcile_completed: int = 0
    reconcile_failed: int = 0
    snapshot_enqueued: int = 0
    snapshot_active: int = 0
    snapshot_completed: int = 0
    snapshot_failed: int = 0
    relations_written: int = 0
    assertions_written: int = 0
    batch_flush_count: int = 0
    batch_flush_by_reason: dict[str, int] = field(default_factory=dict)
    avg_batch_event_count: float = 0.0
    avg_batch_estimated_tokens: float = 0.0
    extract_by_evidence_class: dict[str, int] = field(default_factory=dict)
    skip_by_reason: dict[str, int] = field(default_factory=dict)
    severe_contradiction_hint_count: int = 0


class PipelineState:
    """Runtime resources shared by L2 projection workers and their clear barrier."""

    cognition_store: L2CognitionStore | None
    l1_store: L1EventStore | None
    entity_catalog: L2EntityCatalog | None
    promotion_counter: L2PromotionCounter | None
    llm_service: L2LLMService | None
    semantic_edge_builder: EntityScopedSemanticBuilder | None
    state_change_callback: (
        Callable[[str, str, list[ReconciledTraitOutcome]], Awaitable[None]] | None
    )
    active_entity_callback: Callable[[MemoryEvent, list[L2FocalEntityRef]], Awaitable[None]] | None
    projection_handoff_callback: Callable[[], Awaitable[int]] | None
    extraction_profile_provider: ExtractionProfileProvider | None
    batch_flush_interval_seconds: int
    extract_queue: ExtractionQueue
    reconcile_queue: EntityReviewQueue
    snapshot_queue: EntityReviewQueue
    extract_worker_count: int
    extract_workers: list[asyncio.Task[None]]
    flush_worker: asyncio.Task[None] | None
    reconcile_worker: asyncio.Task[None] | None
    snapshot_worker: asyncio.Task[None] | None
    entity_locks: WeakValueDictionary[str, asyncio.Lock]
    session_entities: SessionEntityBuffer
    entity_resolution_cache: dict[tuple[str, str | None], tuple[str | None, float | None]]
    stats: L2PipelineStats
    projection_consumer: ProjectionJobConsumer
    lifecycle_epoch: int
    operation_guard_factory: Callable[[], Any] | None

    def __init__(
        self,
        cognition_store: Optional[L2CognitionStore],
        *,
        l1_store: Optional[L1EventStore] = None,
        entity_catalog: Optional[L2EntityCatalog] = None,
        llm_service: Optional[L2LLMService] = None,
        state_change_callback: (
            Callable[[str, str, list[ReconciledTraitOutcome]], Awaitable[None]] | None
        ) = None,
        active_entity_callback: (
            Callable[[MemoryEvent, list[L2FocalEntityRef]], Awaitable[None]] | None
        ) = None,
        projection_handoff_callback: Callable[[], Awaitable[int]] | None = None,
        extraction_profile_provider: ExtractionProfileProvider | None = None,
        batch_flush_interval_seconds: int = DEFAULT_L2_BATCH_FLUSH_INTERVAL_SECONDS,
        semantic_edge_builder: Optional[EntityScopedSemanticBuilder] = None,
        promotion_counter: Optional[L2PromotionCounter] = None,
    ) -> None:
        if cognition_store is not None and entity_catalog is None:
            raise ValueError("entity_catalog is required when cognition_store is enabled")
        if cognition_store is not None and llm_service is None:
            raise ValueError("llm_service is required when cognition_store is enabled")
        self.cognition_store = cognition_store
        self.l1_store = l1_store
        self.entity_catalog = entity_catalog
        self.llm_service = llm_service
        self.semantic_edge_builder = semantic_edge_builder
        self.promotion_counter = promotion_counter
        self.state_change_callback = state_change_callback
        self.active_entity_callback = active_entity_callback
        self.projection_handoff_callback = projection_handoff_callback
        self.extraction_profile_provider = extraction_profile_provider
        self.batch_flush_interval_seconds = max(0, int(batch_flush_interval_seconds))
        self.extract_queue = ExtractionQueue(maxsize=DEFAULT_L2_PROJECTION_CLAIM_LIMIT)
        self.claim_lock = asyncio.Lock()
        self.projection_wakeup = asyncio.Event()
        self.reconcile_queue = EntityReviewQueue()
        self.snapshot_queue = EntityReviewQueue()
        self.extract_worker_count = DEFAULT_L2_EXTRACT_WORKER_COUNT
        self.extract_workers = []
        self.flush_worker = None
        self.reconcile_worker = None
        self.snapshot_worker = None
        self.entity_locks = WeakValueDictionary()
        self.session_entities = SessionEntityBuffer()
        self.entity_resolution_cache = {}
        self.resolution_revision = 0
        self.stats = L2PipelineStats()
        self.lifecycle_epoch = 0
        self.operation_guard_factory = None

    def extraction_profiles(self) -> dict[str, ExtractionProfile]:
        """Snapshot the active profiles for extraction and scheduled derivation."""
        provider = self.extraction_profile_provider
        return build_extraction_profile_registry(provider() if provider is not None else ())

    def set_operation_guard_factory(self, factory: Callable[[], Any]) -> None:
        """Bind the unified clear barrier used by every pipeline job."""
        self.operation_guard_factory = factory

    @asynccontextmanager
    async def memory_operation_guard(self) -> AsyncIterator[None]:
        factory = self.operation_guard_factory
        if factory is None:
            yield
            return
        async with factory():
            yield

    def cached_resolution(
        self, key: tuple[str, str | None],
    ) -> tuple[str | None, float | None] | None:
        if self.cognition_store is not None:
            revision = projection_input_revision(self.cognition_store.db_path)
            if self.resolution_revision != revision:
                self.entity_resolution_cache.clear()
                self.resolution_revision = revision
        cached = self.entity_resolution_cache.pop(key, None)
        if cached is not None:
            self.entity_resolution_cache[key] = cached
        return cached

    def remember_resolution(
        self, key: tuple[str, str | None], entity_id: str | None, confidence: float | None,
    ) -> None:
        cache = self.entity_resolution_cache
        if key not in cache and len(cache) >= ENTITY_RESOLUTION_CACHE_LIMIT:
            del cache[next(iter(cache))]
        cache[key] = (entity_id, confidence)

    async def acquire_entity_locks(self, entity_ids: list[str]) -> list[asyncio.Lock]:
        """Acquire per-entity locks in sorted order to prevent deadlocks.

        Returns the list of acquired locks (caller must release them).
        """
        locks: list[asyncio.Lock] = []
        try:
            for entity_id in sorted(set(entity_ids)):
                lock = self.entity_locks.get(entity_id)
                if lock is None:
                    lock = asyncio.Lock()
                    self.entity_locks[entity_id] = lock
                await lock.acquire()
                locks.append(lock)
        except BaseException:
            for lock in reversed(locks):
                lock.release()
            raise
        return locks
