"""Unified L2 cognition store for graph facts and defensive ToM assertions."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Mapping

import aiosqlite
from magi_plugin_sdk.runtime_paths import get_magi_home

from ...core.logger import get_logger
from ...core.sqlite import sqlite_connection_async
from ..clear_generation import (
    advance_memory_clear_generation,
    current_memory_clear_generation,
    memory_clear_generation_on_connection,
)
from ..context_scope import ContextCatalog
from ..context_scope.cache_epoch import invalidate_context_caches
from ..context_scope.catalog import clear_user_contexts
from ..derivation_revision import DerivationRevision
from ..event_contracts import MemoryEvent
from .assertions.contradictions import ContradictionService
from .assertions.feedback import AssertionFeedback
from .assertions.reconcile import AssertionReconciler
from .assertions.snapshots import SnapshotMaterializer
from .assertions.write import AssertionWriter
from .batch_models import L2ProjectionLease
from .claims.outcomes import ClaimTargetOutcomeContext
from .claims.repository import GroundedClaimRepository
from .claims.self_reports import SelfReportRepository
from .corrections.cache_signals import mark_all_subjects_changed, mark_subject_changed
from .corrections.ports import DerivationDependencyRepository
from .corrections.repository import (
    DEFAULT_DERIVATION_MAX_ATTEMPTS,
    DEFAULT_DERIVATION_STALE_RUNNING_SECONDS,
    MemoryCorrectionRepository,
)
from .entities.facets import EntityFacetRepository
from .episodes.store import EpisodeRepository
from .experiences.store import ExperienceRepository
from .extraction.candidates import extract_graph_candidates
from .governance.derivation_refresh import ForgetProjections, rebuild_forgotten_subject_views
from .governance.forgetting import CognitionForgetting
from .governance.source_event_forgetting import SourceEventForgetting
from .graph.conflicts import GraphConflictRepository
from .graph.edge_embeddings import EdgeEmbeddingRepository
from .graph.writes import RelationshipObservation, RelationshipWriter
from .graph_conflicts import (
    GraphConflictRule,
)
from .models import L2KnowledgeEdgeWrite
from .projection.entity_links import (
    EventEntityLinkOutbox,
    _clear_projection_recovery_on_connection,
    _count_projection_recovery_rows,
)
from .projection.jobs import ProjectionJobs
from .read_ports import MemoryContextRepository, MemoryPresentationRepository
from .retrieval.assertions import AssertionQueries
from .retrieval.relationships import RelationshipQueries
from .retrieval.shadow_conflicts import ConflictQueries
from .retrieval.snapshots import SnapshotQueries
from .reviews import PendingReviewProposal, PendingReviewRepository, PendingReviewWriteResult
from .reviews.models import PendingReviewAction, PendingReviewResolution
from .storage.database import CognitionDatabase
from .storage.public_reads import SqliteMemoryPresentationRepository
from .storage.self_reports import SqliteSelfReportRepository

logger = get_logger(__name__)


class L2CognitionStore:
    """Persists structured cognition artifacts derived from L1 events."""

    def __init__(
        self,
        *,
        db_path: str = str(get_magi_home() / "data/memory/memory.db"),
        graph_conflict_rules: Mapping[str, GraphConflictRule | Mapping[str, Any]] | None = None,
        evidence_record_resolver: Callable[[List[str]], Awaitable[Mapping[str, Mapping[str, Any]]]] | None = None,
        evidence_timestamp_resolver: (
            Callable[[List[str]], Awaitable[Mapping[str, float]]] | None
        ) = None,
    ) -> None:
        self.db_path = str(Path(db_path).expanduser())
        self.derivation_dependencies: DerivationDependencyRepository = MemoryCorrectionRepository(self.db_path)
        self.presentation: MemoryPresentationRepository = SqliteMemoryPresentationRepository(self.db_path)
        self.context_catalog: MemoryContextRepository = ContextCatalog(self.db_path)
        self.self_reports: SelfReportRepository = SqliteSelfReportRepository(
            self.db_path, evidence_timestamps=self.resolve_evidence_timestamps,
        )
        self._initialized = False
        database = CognitionDatabase(self.db_path, self.initialize)
        self.claims = GroundedClaimRepository(database)
        self.entity_links = EventEntityLinkOutbox(database)
        self.facets = EntityFacetRepository(database)
        self.episodes = EpisodeRepository(database)
        self.experiences = ExperienceRepository(database)
        self.assertions = AssertionQueries(database)
        self.relationships = RelationshipQueries(database)
        self.snapshot_queries = SnapshotQueries(database)
        self.conflicts = ConflictQueries(database)
        self.edge_embeddings = EdgeEmbeddingRepository(database)
        self.reconciliation = AssertionReconciler(
            self.db_path,
            assertions=self.assertions,
            evidence_keys=self.resolve_independent_evidence_keys,
        )
        self.snapshots = SnapshotMaterializer(
            self.db_path,
            assertions=self.assertions,
            relationships=self.relationships,
            capture_revision=lambda subject: DerivationRevision.capture(self, subject),
        )
        self.contradictions = ContradictionService(database)
        self.feedback = AssertionFeedback(
            database,
            assertions=self.assertions,
            snapshots=self.snapshots,
            notify_change=self._notify_assertion_changed,
            wake_jobs=self.wake_memory_correction_jobs,
            evidence_timestamps=self.resolve_evidence_timestamps,
        )
        self.graph_rules = GraphConflictRepository(database, graph_conflict_rules)

        forget_projections = ForgetProjections(
            entity_links=self.entity_links,
            edge_vector_index=lambda: self._edge_vector_index,
            rebuild_subjects=lambda revisions: rebuild_forgotten_subject_views(host=self, revisions=revisions),
        )
        self.source_forgetting = SourceEventForgetting(
            database,
            projections=forget_projections,
            correction_guard=lambda: self.memory_correction_job_guard(),
            evidence_keys=self.resolve_independent_evidence_keys,
        )
        self.forgetting = CognitionForgetting(
            database,
            projections=forget_projections,
            relationships=self.relationships,
            graph_rules=self.graph_rules,
            wake_jobs=self.wake_memory_correction_jobs,
            evidence_timestamps=self.resolve_evidence_timestamps,
        )
        self.projection_jobs = ProjectionJobs(
            database,
            claims=self.claims,
            links=self.entity_links,
            correction_guard=lambda: self.memory_correction_job_guard(),
        )
        self.edge_embedding_changed = asyncio.Event()
        self._relationship_writer = RelationshipWriter(
            self.db_path, rules=self.graph_rules, evidence_timestamps=self.resolve_evidence_timestamps,
            on_commit=self.edge_embedding_changed.set,
        )
        self._assertion_writer = AssertionWriter(
            self.db_path,
            count_independent_evidence=self.count_independent_evidence,
            evidence_timestamps=self.resolve_evidence_timestamps,
            refresh_snapshot=lambda entity_id, entity_type: self.refresh_entity_snapshot(
                entity_id=entity_id, entity_type=entity_type
            ),
            notify_change=self._notify_assertion_changed,
        )
        self._assertion_change_callback: Callable[[Dict[str, Any]], Awaitable[None]] | None = None
        self._memory_correction_job_handlers: Dict[
            str, Callable[[Mapping[str, Any]], Awaitable[None]]
        ] = {}
        self._memory_correction_job_wakeup: Callable[[], Awaitable[None]] | None = None
        self._memory_correction_job_lock = asyncio.Lock()
        self._evidence_timestamp_resolver = evidence_timestamp_resolver
        self._evidence_record_resolver = evidence_record_resolver
        self._edge_vector_index: Any | None = None
        self._bind_public_operations()

    def _bind_public_operations(self) -> None:
        """Expose typed domain operations on the public cognition facade."""
        self.upsert_grounded_claim = self.claims.upsert_grounded_claim
        self.get_grounded_claim = self.claims.get_grounded_claim
        self.upsert_claim_entity_ref = self.claims.upsert_claim_entity_ref
        self.list_claim_entity_refs = self.claims.list_claim_entity_refs
        self.get_claim_quality_counts = self.claims.get_claim_quality_counts
        self.list_grounded_claims = self.claims.list_grounded_claims
        self.append_claim_projection_outcome = self.claims.append_claim_projection_outcome
        self.list_claim_projection_outcomes = self.claims.list_claim_projection_outcomes

        self.stage_event_entity_link_projections = self.entity_links.stage_event_entity_link_projections
        self.prepare_event_entity_link_outbox = self.entity_links.prepare_event_entity_link_outbox
        self.acknowledge_event_entity_link_projection_batch = self.entity_links.acknowledge_event_entity_link_projection_batch

        self.upsert_entity_facet = self.facets.upsert_entity_facet
        self.list_entity_facets = self.facets.list_entity_facets
        self.filter_entity_ids_by_facet = self.facets.filter_entity_ids_by_facet

        self.create_episode = self.episodes.create_episode
        self.get_episode = self.episodes.get_episode
        self.update_episode = self.episodes.update_episode
        self.list_episodes = self.episodes.list_episodes
        self.count_episodes = self.episodes.count_episodes
        self.merge_episodes = self.episodes.merge_episodes
        self.split_episode = self.episodes.split_episode
        self.find_recent_candidate_episode = self.episodes.find_recent_candidate_episode
        self.list_standout_episodes = self.episodes.list_standout_episodes
        self.index_episode_fts = self.episodes.index_episode_fts
        self.search_episodes_fts = self.episodes.search_episodes_fts
        self.add_episode_events = self.episodes.add_episode_events
        self.count_episode_events = self.episodes.count_episode_events
        self.list_episode_events = self.episodes.list_episode_events
        self.find_episode_for_event = self.episodes.find_episode_for_event
        self.remove_episode_events = self.episodes.remove_episode_events

        self.summary_sources_are_active = self.experiences.summary_sources_are_active
        self.validate_experience_sources = self.experiences.validate_experience_sources
        self.forget_experience_drafts_for_source_events = self.experiences.forget_experience_drafts_for_source_events
        self.create_experience_draft = self.experiences.create_experience_draft
        self.get_experience_draft = self.experiences.get_experience_draft
        self.list_experience_drafts = self.experiences.list_experience_drafts
        self.update_experience_draft = self.experiences.update_experience_draft
        self.edit_experience_draft = self.experiences.edit_experience_draft
        self.replace_experience_chapters = self.experiences.replace_experience_chapters
        self.list_experience_chapters = self.experiences.list_experience_chapters
        self.create_experience_seed = self.experiences.create_experience_seed
        self.get_experience_seed = self.experiences.get_experience_seed
        self.list_experience_seeds = self.experiences.list_experience_seeds
        self.update_experience_seed = self.experiences.update_experience_seed
        self.add_experience_seed_evidence = self.experiences.add_experience_seed_evidence
        self.list_experience_seed_evidence = self.experiences.list_experience_seed_evidence
        self.create_experience = self.experiences.create_experience
        self.get_experience = self.experiences.get_experience
        self.list_experiences = self.experiences.list_experiences
        self.annotate_experience = self.experiences.annotate_experience
        self.update_experience = self.experiences.update_experience
        self.add_experience_members = self.experiences.add_experience_members
        self.replace_experience_members = self.experiences.replace_experience_members
        self.list_experience_members = self.experiences.list_experience_members
        self.count_experience_members = self.experiences.count_experience_members
        self.recompute_experience_counts = self.experiences.recompute_experience_counts

        self.list_current_assertions = self.assertions.list_current_assertions
        self.iter_current_assertions = self.assertions.iter_current_assertions
        self.batch_list_current_assertions = self.assertions.batch_list_current_assertions
        self.count_tom_assertions = self.assertions.count_tom_assertions
        self.list_tom_assertions = self.assertions.list_tom_assertions
        self.list_assertions_for_episode = self.assertions.list_assertions_for_episode
        self.expire_session_decay_assertions = self.assertions.expire_session_decay_assertions
        self.list_assertions_by_status = self.assertions.list_assertions_by_status
        self.get_tom_assertion = self.assertions.get_tom_assertion
        self.batch_list_tom_assertions = self.assertions.batch_list_tom_assertions

        self.list_current_relationships = self.relationships.list_current_relationships
        self.batch_list_current_relationships = self.relationships.batch_list_current_relationships
        self.count_relationships = self.relationships.count_relationships
        self.get_relationships = self.relationships.get_relationships
        self.get_relationship = self.relationships.get_relationship
        self.find_edges_by_event_ids = self.relationships.find_edges_by_event_ids
        self.find_edges_by_event_id = self.relationships.find_edges_by_event_id
        self.batch_get_relationships = self.relationships.batch_get_relationships

        self.get_tom_snapshot = self.snapshot_queries.get_tom_snapshot
        self.count_tom_snapshots = self.snapshot_queries.count_tom_snapshots
        self.list_tom_snapshots = self.snapshot_queries.list_tom_snapshots
        self.batch_get_tom_snapshots = self.snapshot_queries.batch_get_tom_snapshots

        self.get_shadow_conflict_pairs = self.conflicts.get_shadow_conflict_pairs
        self.list_shadow_conflicts = self.conflicts.list_shadow_conflicts

        self.get_pending_edge_embeddings = self.edge_embeddings.get_pending_edge_embeddings
        self.update_edge_embedding_status = self.edge_embeddings.update_edge_embedding_status
        self.search_edges_by_embedding = self.edge_embeddings.search_edges_by_embedding

        self.reconcile_entity = self.reconciliation.reconcile_entity

        self.refresh_entity_snapshot = self.snapshots.refresh_entity_snapshot

        self.apply_contradiction_hint = self.contradictions.apply_contradiction_hint

        self.apply_user_feedback = self.feedback.apply_user_feedback
        self.apply_assertion_correction = self.feedback.apply_assertion_correction
        self.revert_assertion_correction = self.feedback.revert_assertion_correction
        self.get_assertion_correction_history = self.feedback.get_assertion_correction_history
        self.list_assertion_corrections = self.feedback.list_assertion_corrections
        self.resolve_shadow_conflict = self.feedback.resolve_shadow_conflict

        self.resolve_graph_conflicts = self.graph_rules.resolve_graph_conflicts
        self.list_graph_conflict_rules = self.graph_rules.list_graph_conflict_rules
        self.upsert_graph_conflict_rule = self.graph_rules.upsert_graph_conflict_rule
        self.relationship_slot_key_for = self.graph_rules.relationship_slot_key_for

        self.is_source_event_tombstoned = self.source_forgetting.is_source_event_tombstoned
        self.tombstone_source_events = self.source_forgetting.tombstone_source_events
        self.forget_source_events = self.source_forgetting.forget_source_events

        self.reject_edge = self.forgetting.reject_edge
        self.apply_relationship_correction = self.forgetting.apply_relationship_correction
        self.revert_relationship_correction = self.forgetting.revert_relationship_correction
        self.get_relationship_correction_history = self.forgetting.get_relationship_correction_history
        self.list_relationship_corrections = self.forgetting.list_relationship_corrections
        self.forget_entity = self.forgetting.forget_entity
        self.forget_time_range = self.forgetting.forget_time_range
        self.forget_episode = self.forgetting.forget_episode

        self.enqueue_projection_job = self.projection_jobs.enqueue_projection_job
        self.has_projection_job = self.projection_jobs.has_projection_job
        self.claim_ready_projection_jobs = self.projection_jobs.claim_ready_projection_jobs
        self.claim_projection_jobs = self.projection_jobs.claim_projection_jobs
        self.request_projection_replay = self.projection_jobs.request_projection_replay
        self.retry_failed_projection_jobs = self.projection_jobs.retry_failed_projection_jobs
        self.recover_foreign_projection_jobs = self.projection_jobs.recover_foreign_projection_jobs
        self.mark_projection_jobs_running = self.projection_jobs.mark_projection_jobs_running
        self.bind_projection_job_batch = self.projection_jobs.bind_projection_job_batch
        self.complete_projection_jobs = self.projection_jobs.complete_projection_jobs
        self.touch_running_projection_jobs = self.projection_jobs.touch_running_projection_jobs
        self.fail_projection_jobs = self.projection_jobs.fail_projection_jobs
        self.requeue_stale_projection_jobs = self.projection_jobs.requeue_stale_projection_jobs
        self.get_projection_backlog_stats = self.projection_jobs.get_projection_backlog_stats
        self.get_projection_failure_summary = self.projection_jobs.get_projection_failure_summary
        self.list_projection_failure_records = self.projection_jobs.list_projection_failure_records
        self.set_projection_failure_disposition = self.projection_jobs.set_projection_failure_disposition

    def set_edge_vector_index(self, edge_vector_index: Any | None) -> None:
        """Bind the optional vec_l2_edges vector index for immediate cleanup on forget/correction."""
        self._edge_vector_index = edge_vector_index

    async def resolve_independent_evidence_keys(self, event_ids: List[str]) -> Dict[str, str]:
        """Resolve evidence groups from L1; standalone callers own their event identity contract."""
        from ..evidence.independence import independent_evidence_key
        ids = dict.fromkeys(str(value) for value in event_ids if value)
        if self._evidence_record_resolver is None:
            return {identity: identity for identity in ids}
        records = await self._evidence_record_resolver(list(ids))
        return {identity: independent_evidence_key(record) for identity, record in records.items() if identity in ids}

    async def count_independent_evidence(self, event_ids: List[str]) -> int:
        """Count independent support while retaining every source event for forgetting."""
        return len(set((await self.resolve_independent_evidence_keys(event_ids)).values()))

    async def resolve_evidence_timestamps(
        self,
        event_ids: List[str],
    ) -> Dict[str, float]:
        """Resolve canonical L1 occurrence times when the unified store is available."""
        normalized = list(dict.fromkeys(str(event_id) for event_id in event_ids if event_id))
        if not normalized or self._evidence_timestamp_resolver is None:
            return {}
        resolved = await self._evidence_timestamp_resolver(normalized)
        return {
            str(event_id): float(observed_at)
            for event_id, observed_at in resolved.items()
            if str(event_id) in normalized
        }

    async def initialize(self) -> None:
        """Verify cognition schema (alembic-managed) is reachable."""
        if self._initialized:
            return

        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        async with sqlite_connection_async(self.db_path) as db:
            await memory_clear_generation_on_connection(db)
            await self.graph_rules.reload_on_connection(db)
            await db.commit()
        self._initialized = True

    async def upsert_knowledge_edge(
        self,
        *,
        subject_id: str,
        subject_type: str,
        predicate: str,
        object_id: str,
        object_type: str,
        fact_kind: str | None = None,
        evidence_event_ids: List[str],
        confidence: float,
        observed_at: float,
        source_type: str,
        extraction_method: str = "rule",
        evidence_text: str = "",
        expires_at: float | None = None,
        valid_from: float | None = None,
        valid_to: float | None = None,
        evidence_class: str | None = None,
        scope: Mapping[str, Any] | None = None,
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> str:
        """Insert or refresh a knowledge-graph edge."""
        await self.initialize()
        return await self._relationship_writer.upsert(
            RelationshipObservation(
                subject_id=subject_id,
                subject_type=subject_type,
                predicate=predicate,
                object_id=object_id,
                object_type=object_type,
                fact_kind=fact_kind,
                evidence_event_ids=evidence_event_ids,
                confidence=confidence,
                observed_at=observed_at,
                source_type=source_type,
                extraction_method=extraction_method,
                evidence_text=evidence_text,
                expires_at=expires_at,
                valid_from=valid_from,
                valid_to=valid_to,
                evidence_class=evidence_class,
                scope=scope,
            ),
            projection_leases=projection_leases,
        )

    async def upsert_knowledge_edge_with_receipt(
        self,
        edge_write: Mapping[str, Any],
        *,
        claim_outcome_context: ClaimTargetOutcomeContext,
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> dict[str, Any]:
        """Atomically persist one edge, its Claim outcome, and a receipt."""

        await self.initialize()
        return await self._relationship_writer.upsert_knowledge_edge_with_receipt(
            edge_write, claim_outcome_context=claim_outcome_context, projection_leases=projection_leases,
        )

    async def upsert_knowledge_edges(
        self,
        edge_writes: Iterable[Mapping[str, Any]],
        *,
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> list[str]:
        """Insert or refresh multiple knowledge-graph edges in one transaction."""
        await self.initialize()
        return await self._relationship_writer.upsert_knowledge_edges(
            edge_writes, projection_leases=projection_leases,
        )

    async def corroborate_edge(
        self,
        *,
        triple_id: str,
        evidence_event_ids: List[str],
        new_confidence: float,
        observed_at: float,
        evidence_text: str = "",
    ) -> bool:
        """Corroborate an edge through the same governed write path as every upsert."""
        await self.initialize()
        return await self._relationship_writer.corroborate_edge(
            triple_id=triple_id, evidence_event_ids=evidence_event_ids,
            new_confidence=new_confidence, observed_at=observed_at, evidence_text=evidence_text,
        )

    def build_rule_graph_candidates(self, event: MemoryEvent) -> list[L2KnowledgeEdgeWrite]:
        """Build deterministic graph candidates from lightweight rules."""
        return extract_graph_candidates(event)

    async def upsert_assertion_candidate(
        self,
        candidate: Dict[str, Any],
        *,
        projection_leases: Iterable[L2ProjectionLease] = (),
        post_turn_effect_key: str | None = None,
    ) -> str:
        """Persist a normalized assertion candidate."""
        await self.initialize()
        result = await self._assertion_writer.upsert(
            candidate,
            projection_leases=projection_leases,
            post_turn_effect_key=post_turn_effect_key,
        )
        return result.assertion_id

    async def upsert_derived_assertion(self, candidate: dict[str, Any]) -> bool:
        """Report whether the governed write changed an assertion or its evidence."""
        await self.initialize()
        result = await self._assertion_writer.upsert(candidate, derived_from_observations=True)
        return result.persisted and result.changed

    async def upsert_assertion_candidate_with_receipt(
        self,
        candidate: Dict[str, Any],
        *,
        claim_outcome_context: ClaimTargetOutcomeContext,
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> dict[str, Any]:
        """Atomically persist an assertion, Claim outcomes, and a receipt."""

        lease_items = list(projection_leases)
        if not lease_items:
            raise ValueError("projection_leases are required for assertion receipts")
        await self.initialize()
        result = await self._assertion_writer.upsert(
            candidate,
            claim_outcome_context=claim_outcome_context,
            projection_leases=lease_items,
        )
        return {
            "assertion_id": result.assertion_id,
            "governance_action": result.governance_action.value,
            "persisted": result.persisted,
            "reason_code": result.reason_code,
        }

    async def upsert_pending_review_with_receipt(
        self,
        proposal: PendingReviewProposal,
        *,
        claim_outcome_context: ClaimTargetOutcomeContext,
        projection_leases: Iterable[L2ProjectionLease],
    ) -> PendingReviewWriteResult:
        """Atomically persist a pending review and its Claim target receipts."""

        await self.initialize()
        return await PendingReviewRepository(self.db_path).upsert_with_receipt(
            proposal,
            claim_outcome_context=claim_outcome_context,
            projection_leases=projection_leases,
        )

    async def list_pending_reviews(
        self,
        *,
        subject_id: str | None = None,
        status: str = "pending",
        limit: int | None = 100,
    ) -> list[dict[str, Any]]:
        """List governed pending-memory review records."""

        await self.initialize()
        return await PendingReviewRepository(self.db_path).list(
            subject_id=subject_id,
            status=status,
            limit=limit,
        )

    async def latest_pending_review_change_at(self, *, subject_id: str) -> float:
        """Return the newest governed-review mutation for one subject."""

        await self.initialize()
        return await PendingReviewRepository(self.db_path).latest_change_at(
            subject_id=subject_id,
        )

    async def resolve_pending_review(
        self,
        *,
        review_id: str,
        action: PendingReviewAction,
        expected_version: int,
        resolved_by: str,
        resolution_event_id: str,
        edit: Mapping[str, Any] | None = None,
        route_contract_version: int,
        evidence_rule_version: int,
    ) -> PendingReviewResolution:
        """Resolve one pending review through the transactional command path."""

        await self.initialize()
        resolution = await PendingReviewRepository(self.db_path).resolve(
            assertion_writer=self._assertion_writer,
            review_id=review_id,
            action=action,
            expected_version=expected_version,
            resolved_by=resolved_by,
            resolution_event_id=resolution_event_id,
            edit=edit,
            route_contract_version=route_contract_version,
            evidence_rule_version=evidence_rule_version,
        )
        if resolution.assertion_id is not None:
            async with sqlite_connection_async(self.db_path) as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(
                    "SELECT * FROM tom_trait_assertions WHERE assertion_id = ?",
                    (resolution.assertion_id,),
                ) as cursor:
                    row = await cursor.fetchone()
            if row is not None:
                assertion = dict(row)
                await self.refresh_entity_snapshot(
                    entity_id=str(assertion["entity_id"]),
                    entity_type=str(assertion["entity_type"]),
                )
                await self._notify_assertion_changed(assertion)
        return resolution

    def set_assertion_change_callback(
        self,
        callback: Callable[[Dict[str, Any]], Awaitable[None]] | None,
    ) -> None:
        """Register an async callback invoked after assertion changes commit."""
        self._assertion_change_callback = callback

    async def _notify_assertion_changed(self, assertion: Dict[str, Any]) -> None:
        callback = self._assertion_change_callback
        if callback is None:
            return
        await callback(assertion)

    async def current_subject_revision(self, subject_key: str) -> int:
        """Return the correction revision governing derived views for a subject."""
        return await MemoryCorrectionRepository(self.db_path).current_subject_revision(subject_key)

    async def active_correction_evidence_event_ids(
        self,
        event_ids: List[str],
    ) -> set[str]:
        """Return L1 evidence IDs deferred to active correction-governed claims."""
        await self.initialize()
        return await MemoryCorrectionRepository(self.db_path).active_correction_evidence_event_ids(
            event_ids
        )

    async def current_clear_generation(self) -> int:
        """Return the durable generation advanced by destructive clears."""
        await self.initialize()
        return await current_memory_clear_generation(self.db_path)

    def register_memory_correction_job_handler(
        self,
        job_kind: str,
        handler: Callable[[Mapping[str, Any]], Awaitable[None]],
    ) -> None:
        """Register a composed runtime handler for a durable correction follow-up."""
        self._memory_correction_job_handlers[str(job_kind)] = handler

    def get_memory_correction_job_handlers(
        self,
    ) -> Dict[str, Callable[[Mapping[str, Any]], Awaitable[None]]]:
        """Return a snapshot of composed correction follow-up handlers."""
        return dict(self._memory_correction_job_handlers)

    def set_memory_correction_job_wakeup(
        self,
        callback: Callable[[], Awaitable[None]] | None,
    ) -> None:
        """Register the runtime scheduler wakeup for durable correction jobs."""
        self._memory_correction_job_wakeup = callback

    async def wake_memory_correction_jobs(self) -> bool:
        """Wake the scheduler without making the user request drain the queue."""
        callback = self._memory_correction_job_wakeup
        if callback is None:
            return False
        try:
            await callback()
        except Exception as exc:
            logger.warning(
                "Memory correction scheduler wakeup failed",
                error=str(exc),
            )
            return False
        return True

    @asynccontextmanager
    async def memory_correction_job_guard(self) -> AsyncIterator[None]:
        """Serialize correction derivation and destructive memory operations."""
        async with self._memory_correction_job_lock:
            yield

    async def get_memory_correction_derivation_state(self, correction_id: str) -> str:
        """Return whether all durable correction follow-ups have completed."""
        return await MemoryCorrectionRepository(self.db_path).derivation_state_for_correction(
            correction_id
        )

    async def process_memory_correction_jobs(
        self,
        *,
        l3_store: Any | None = None,
        limit: int = 50,
        recover_interrupted: bool = False,
        recover_stale_after_seconds: float | None = None,
        max_attempts: int = DEFAULT_DERIVATION_MAX_ATTEMPTS,
    ) -> Dict[str, int]:
        """Rebuild correction-sensitive derived views from durable jobs."""
        from .corrections.derivations import CorrectionDerivationRunner

        async with self.memory_correction_job_guard():
            repository = MemoryCorrectionRepository(self.db_path)
            activated, subject_revisions = await repository.activate_due_situation_changes(
                limit=limit,
            )
            for subject_key in subject_revisions:
                mark_subject_changed(self.db_path, subject_key)
            if recover_stale_after_seconds is not None:
                await repository.recover_stale_running_jobs(
                    stale_after_seconds=recover_stale_after_seconds,
                    max_attempts=max_attempts,
                )
            stats = await CorrectionDerivationRunner(
                db_path=self.db_path,
                l2_store=self,
                l3_store=l3_store,
            ).run_pending(
                limit=limit,
                recover_interrupted=recover_interrupted,
                max_attempts=max_attempts,
            )
            return {**stats, "activated": activated}

    async def next_memory_correction_job_wakeup_at(
        self,
        *,
        stale_after_seconds: float = DEFAULT_DERIVATION_STALE_RUNNING_SECONDS,
        max_attempts: int = DEFAULT_DERIVATION_MAX_ATTEMPTS,
    ) -> float | None:
        """Return when the scheduler should next inspect durable correction jobs."""
        return await MemoryCorrectionRepository(self.db_path).next_derivation_wakeup_at(
            stale_after_seconds=stale_after_seconds,
            max_attempts=max_attempts,
        )

    def get_statistics(self) -> Dict[str, Any]:
        """Return lightweight counts for API reporting."""
        return {
            "db_path": self.db_path,
        }

    async def clear(
        self,
        *,
        entity_link_clear_generation: int | None = None,
    ) -> int:
        """Delete cognition artifacts without orphaning L1 projections.

        A store with durable entity-link projection lineage can only be fully
        cleared by the unified cross-database clear flow, after that flow has
        fenced the outbox and successfully cleared L1.
        """
        await self.initialize()
        async with self.memory_correction_job_guard():
            async with sqlite_connection_async(self.db_path) as db:
                await db.execute("BEGIN IMMEDIATE")
                try:
                    async with db.execute("SELECT COUNT(*) FROM tom_trait_assertions") as cursor:
                        row = await cursor.fetchone()
                        count = int(row[0]) if row else 0
                    projection_recovery_rows = await _count_projection_recovery_rows(db)
                    if projection_recovery_rows and entity_link_clear_generation is None:
                        raise RuntimeError(
                            "L2 clear with entity-link projections requires unified memory clear"
                        )
                    if entity_link_clear_generation is None:
                        clear_generation = await advance_memory_clear_generation(db)
                    else:
                        clear_generation = await memory_clear_generation_on_connection(db)
                        if int(entity_link_clear_generation) != clear_generation:
                            raise RuntimeError("entity-link projection clear generation is stale")
                    async with db.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ) as cursor:
                        existing_tables = {str(row[0]) for row in await cursor.fetchall()}
                    if {
                        "memory_context_catalog",
                        "memory_context_aliases",
                        "memory_context_bindings",
                    }.issubset(existing_tables):
                        await clear_user_contexts(db)
                    for table in L2_USER_CONTENT_TABLES:
                        if table not in existing_tables:
                            continue
                        await db.execute(f"DELETE FROM {table}")
                    if entity_link_clear_generation is not None:
                        await _clear_projection_recovery_on_connection(
                            db,
                            expected_clear_generation=clear_generation,
                        )
                    elif not projection_recovery_rows:
                        await db.execute("DELETE FROM l2_projection_jobs")
                    await db.commit()
                    invalidate_context_caches(self.db_path)
                except Exception:
                    await db.rollback()
                    raise
        mark_all_subjects_changed(self.db_path)
        return count


L2_USER_CONTENT_TABLES = (
    "l2_preference_exclusion_effects",
    "l2_pending_reviews",
    "l2_claim_projection_outcomes",
    "l2_claim_entity_refs",
    "l2_claim_evidence",
    "l2_grounded_claims",
    "memory_derivation_jobs",
    "memory_derivation_dependencies",
    "memory_correction_forget_barriers",
    "memory_forget_evidence_events",
    "memory_forget_claim_rules",
    "memory_time_range_forget_barriers",
    "memory_entity_projection_identity_blocks",
    "memory_projection_blocks",
    "memory_forget_operation_refs",
    "memory_forget_operation_events",
    "memory_forget_operations",
    "memory_source_event_tombstones",
    "memory_claim_evidence_events",
    "memory_correction_evidence_fail_closed",
    "memory_correction_evidence_events",
    "memory_relationship_conflict_effects",
    "memory_correction_request_fingerprints",
    "memory_correction_revert_blocks",
    "memory_correction_rules",
    "memory_corrections",
    "memory_subject_revisions",
    "knowledge_graph_versions",
    "knowledge_graph",
    "entity_facets",
    "tom_trait_assertions",
    "tom_snapshots",
    "user_profile_projection",
    "user_portrait_projection",
    "experience_seed_evidence",
    "experience_seeds",
    "experience_key_events",
    "experience_members",
    "experience_chapters",
    "experience_drafts",
    "experiences",
    "episodes_fts",
    "episode_events",
    "episodes",
    "l2_promotion_seen",
    "l2_promotion_counter",
)


__all__ = ["L2CognitionStore", "L2_USER_CONTENT_TABLES"]
