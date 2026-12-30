"""Compose L2 projection admission, extraction, entity resolution and storage."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Awaitable, Callable, Optional

from magi.memory.l2.pipeline.claim_persistence import ClaimWriter
from magi.memory.l2.pipeline.context import ProjectionContext
from magi.memory.l2.pipeline.entities.helpers import EntityEvidence
from magi.memory.l2.pipeline.entities.id_resolution import EntityIdentifier
from magi.memory.l2.pipeline.entities.resolution import EntityResolver
from magi.memory.l2.pipeline.entities.side_effects import EntityLinks
from magi.memory.l2.pipeline.extraction import BatchExtractor
from magi.memory.l2.pipeline.lifecycle import PipelineLifecycle
from magi.memory.l2.pipeline.persistence import ProjectionWriter
from magi.memory.l2.pipeline.projection_flow import ClaimMaterializer
from magi.memory.l2.pipeline.queueing import ProjectionQueues
from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues
from magi.memory.l2.pipeline.validation.graph_candidates import GraphCandidateValidator
from magi.memory.l2.pipeline.validation.graph_resolution import GraphEndpointResolver
from magi.memory.l2.pipeline.validation.phase1_graph import ClaimGraphProjector
from magi.memory.l2.pipeline.validation.structured_entity_hints import StructuredEntityHints
from magi.memory.l2.pipeline.validation.structured_facet_hints import StructuredFacetHints
from magi.memory.l2.pipeline.validation.structured_graph_hints import StructuredGraphHints
from magi.memory.l2.pipeline.workers import ProjectionWorkers

from ...event_contracts import MemoryEvent
from ...hybrid_retrieval.entity_semantic_builder import EntityScopedSemanticBuilder
from ...l1.event_store import L1EventStore
from ..batching_policy import (
    DEFAULT_L2_MAX_ESTIMATED_TOKENS_PER_BATCH,
    DEFAULT_L2_MAX_EVENTS_PER_BATCH,
)
from ..entities.catalog import L2EntityCatalog
from ..extraction_profiles import ExtractionProfile
from ..llm_service import L2LLMService
from ..models import (
    L2FocalEntityRef,
    ReconciledTraitOutcome,
    ResolvedEntityMention,
)
from ..promotion_counter import L2PromotionCounter
from ..store import L2CognitionStore
from .queueing import DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS
from .state import (
    DEFAULT_L2_BATCH_FLUSH_INTERVAL_SECONDS,
    DEFAULT_L2_EXTRACT_WORKER_COUNT,
    DEFAULT_L2_PROJECTION_CLAIM_LIMIT,
    DEFAULT_L2_PROJECTION_STALE_QUEUED_TIMEOUT_SECONDS,
    DEFAULT_L2_PROJECTION_STALE_RUNNING_TIMEOUT_SECONDS,
    L2PipelineStats,
)


class L2Pipeline:
    """Own asynchronous L2 projection workers, queues and storage collaborators."""

    def __init__(
        self,
        cognition_store: Optional[L2CognitionStore],
        *,
        l1_store: Optional[L1EventStore] = None,
        entity_catalog: Optional[L2EntityCatalog] = None,
        llm_service: Optional[L2LLMService] = None,
        projection_delay: Callable[[], float] | None = None,
        state_change_callback: (
            Callable[[str, str, list[ReconciledTraitOutcome]], Awaitable[None]] | None
        ) = None,
        active_entity_callback: (
            Callable[[MemoryEvent, list[L2FocalEntityRef]], Awaitable[None]] | None
        ) = None,
        projection_handoff_callback: Callable[[], Awaitable[int]] | None = None,
        extraction_profile_provider: Callable[[], Iterable[Any]] | None = None,
        batch_flush_interval_seconds: int = DEFAULT_L2_BATCH_FLUSH_INTERVAL_SECONDS,
        semantic_edge_builder: Optional[EntityScopedSemanticBuilder] = None,
        promotion_counter: Optional[L2PromotionCounter] = None,
    ) -> None:
        self.state = PipelineState(
            cognition_store,
            l1_store=l1_store,
            entity_catalog=entity_catalog,
            llm_service=llm_service,
            state_change_callback=state_change_callback,
            active_entity_callback=active_entity_callback,
            projection_handoff_callback=projection_handoff_callback,
            extraction_profile_provider=extraction_profile_provider,
            batch_flush_interval_seconds=batch_flush_interval_seconds,
            semantic_edge_builder=semantic_edge_builder,
            promotion_counter=promotion_counter,
        )
        self.persistence = ProjectionWriter(state=self.state)
        self.values = ProjectionValues(state=self.state)
        self.context = ProjectionContext(state=self.state, values=self.values)
        self.entity_evidence = EntityEvidence(state=self.state, values=self.values)
        self.entity_ids = EntityIdentifier(state=self.state, values=self.values)
        self.queues = ProjectionQueues(state=self.state, values=self.values, projection_delay=projection_delay)
        self.claim_graph = ClaimGraphProjector(values=self.values)
        self.entity_hints = StructuredEntityHints(state=self.state, values=self.values)
        self.links = EntityLinks(entity_evidence=self.entity_evidence, state=self.state)
        self.endpoints = GraphEndpointResolver(
            entity_evidence=self.entity_evidence,
            state=self.state,
            values=self.values,
        )
        self.entities = EntityResolver(
            entity_evidence=self.entity_evidence,
            entity_ids=self.entity_ids,
            state=self.state,
            values=self.values,
        )
        self.claims = ClaimWriter(endpoints=self.endpoints, state=self.state, values=self.values)
        self.graph_validation = GraphCandidateValidator(endpoints=self.endpoints, values=self.values)
        self.graph_hints = StructuredGraphHints(endpoints=self.endpoints, values=self.values)
        self.facet_hints = StructuredFacetHints(endpoints=self.endpoints, values=self.values)
        self.materializer = ClaimMaterializer(
            claim_graph=self.claim_graph,
            claims=self.claims,
            entity_evidence=self.entity_evidence,
            links=self.links,
            persistence=self.persistence,
            state=self.state,
        )
        self.extraction = BatchExtractor(
            claims=self.claims,
            context=self.context,
            entities=self.entities,
            entity_evidence=self.entity_evidence,
            entity_hints=self.entity_hints,
            facet_hints=self.facet_hints,
            graph_hints=self.graph_hints,
            links=self.links,
            materializer=self.materializer,
            persistence=self.persistence,
            state=self.state,
            values=self.values,
        )
        self.workers = ProjectionWorkers(
            extraction=self.extraction,
            queues=self.queues,
            state=self.state,
            values=self.values,
        )
        self.lifecycle = PipelineLifecycle(
            links=self.links,
            queues=self.queues,
            state=self.state,
            workers=self.workers,
        )
        self.state.projection_consumer = self.lifecycle.new_projection_consumer()

    def set_operation_guard_factory(self, factory: Callable[[], Any]) -> None:
        self.state.set_operation_guard_factory(factory)

    @property
    def is_running(self) -> bool:
        return self.state.stats.is_running

    @property
    def cognition_store(self) -> L2CognitionStore | None:
        return self.state.cognition_store

    def extraction_profiles(self) -> dict[str, ExtractionProfile]:
        return self.state.extraction_profiles()

    async def start(self) -> None:
        await self.lifecycle.start()

    async def shutdown(self) -> None:
        await self.lifecycle.shutdown()

    async def abort_for_clear(self) -> None:
        await self.lifecycle.abort_for_clear()

    async def reset_after_clear(self) -> None:
        await self.lifecycle.reset_after_clear()

    async def enqueue_entities(self, entity_ids: list[str]) -> bool:
        return await self.queues.enqueue_entities(entity_ids)

    async def enqueue_snapshot_refresh(self, entity_ids: list[str]) -> bool:
        return await self.queues.enqueue_snapshot_refresh(entity_ids)

    async def flush_session(self, session_id: str) -> list[str]:
        return await self.queues.flush_session(session_id)

    def notify_projection_work(self) -> None:
        """Wake the consumer after a durable admission commits."""
        self.state.projection_wakeup.set()

    async def flush_pending_projection_jobs(self) -> int:
        return await self.queues.flush_pending_projection_jobs()

    def get_statistics(self) -> dict[str, Any]:
        return self.queues.get_statistics()


__all__ = [
    "DEFAULT_L2_BATCH_FLUSH_INTERVAL_SECONDS",
    "DEFAULT_L2_EXTRACT_WORKER_COUNT",
    "DEFAULT_L2_FLUSH_POLL_INTERVAL_SECONDS",
    "DEFAULT_L2_MAX_ESTIMATED_TOKENS_PER_BATCH",
    "DEFAULT_L2_MAX_EVENTS_PER_BATCH",
    "DEFAULT_L2_PROJECTION_CLAIM_LIMIT",
    "DEFAULT_L2_PROJECTION_STALE_QUEUED_TIMEOUT_SECONDS",
    "DEFAULT_L2_PROJECTION_STALE_RUNNING_TIMEOUT_SECONDS",
    "L2Pipeline",
    "L2PipelineStats",
    "ResolvedEntityMention",
]
