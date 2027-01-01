"""Grounded L2 retrieval over governed claims, snapshots, episodes and experiences."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from ...utils.diagnostic_logging import full_content_logging_enabled
from .grounding import L2GroundingPlan, build_grounding_plan
from .governed_l2_recall import (
    GovernedL2RecallView,
    governed_temporal_bounds,
)
from .l2_entity_resolution import resolve_entities, resolve_graph_targets
from .l2_fusion import fuse_l2_candidates, project_candidates
from .l2_intent import enrich_l2_conditions
from .l2_knowledge_retriever import retrieve_knowledge
from .predicate_resolver import resolve_predicates
from .l2_subdomain_retrievers import (
    retrieve_assertions,
    retrieve_episodes,
    retrieve_experiences,
    retrieve_snapshots,
)
from .models import L2Conditions, RetrievalConfig, TimeRange
from .protocols import EmbeddingServiceProtocol, EntityCatalogProtocol, L2StoreProtocol
from .retained_scope import current_retained_scope

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _L2ChannelResults:
    knowledge_edges: list[dict[str, Any]]
    assertions: list[dict[str, Any]]
    snapshots: list[dict[str, Any]]
    episodes: list[dict[str, Any]]
    experiences: list[dict[str, Any]]
    assertion_retrieval_trace: dict[str, Any]


class L2Handler:
    """Resolve structured query conditions once and project the visible evidence."""

    def __init__(
        self,
        l2_store: L2StoreProtocol,
        entity_catalog: EntityCatalogProtocol | None = None,
        embedding_service: EmbeddingServiceProtocol | None = None,
        edge_vector_index: Any | None = None,
        l1_store: Any | None = None,
        config: RetrievalConfig | None = None,
        llm_provider_bridge: Any | None = None,
    ) -> None:
        self._store = l2_store
        self._entity_catalog = entity_catalog
        self._embedding_service = embedding_service
        self._edge_vector_index = edge_vector_index
        self._l1_store = l1_store
        self._config = config or RetrievalConfig()
        self._llm_provider_bridge = llm_provider_bridge

    @property
    def store(self) -> L2StoreProtocol:
        """Read-only access to the underlying L2 store instance."""
        return self._store

    async def execute(
        self,
        conditions: L2Conditions,
        time_range: TimeRange | None = None,
        *,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Query L2 using the grounded hybrid retrieval pipeline.

        Flow:
        1. Resolve entities from query text
        2. Build L2GroundingPlan (deterministic, no LLM)
        3. Run subdomain retrievers concurrently
        4. Fuse and rank candidates
        5. Project back to typed output
        """
        plan = await self._build_query_plan(
            conditions,
            user_id=user_id,
            time_range=time_range,
        )

        channels = await self._retrieve_l2_channels(
            plan,
            conditions,
            time_range=time_range,
            user_id=user_id,
        )

        candidates = fuse_l2_candidates(
            plan,
            knowledge_edges=channels.knowledge_edges,
            assertions=channels.assertions,
            snapshots=channels.snapshots,
            episodes=channels.episodes,
            top_k=conditions.limit * 2,
        )

        projected = project_candidates(candidates)
        results = _build_query_results(projected, channels.experiences)
        results["trace"] = _build_execution_trace(plan, channels, candidates, results)

        if full_content_logging_enabled():
            logger.info("L2 retrieval executed | %s", results["trace"])
        else:
            logger.info(
                "L2 retrieval executed | entity_cards=%d relationships=%d "
                "assertions=%d episodes=%d experiences=%d",
                len(results.get("entity_cards", [])),
                len(results.get("relationships", [])),
                len(results.get("assertions", [])),
                len(results.get("episodes", [])),
                len(results.get("experiences", [])),
            )
        return results

    async def _build_query_plan(
        self,
        conditions: L2Conditions,
        *,
        time_range: TimeRange | None,
        user_id: str | None,
    ) -> L2GroundingPlan:
        enrich_l2_conditions(conditions)
        resolved_entities = await resolve_entities(conditions, self._entity_catalog)

        await resolve_predicates(conditions, embedding_service=self._embedding_service)

        return build_grounding_plan(
            conditions,
            resolved_entities=resolved_entities,
            resolved_targets=await resolve_graph_targets(conditions, self._entity_catalog),
            user_id=user_id,
            time_range=time_range,
        )

    async def _retrieve_l2_channels(
        self,
        plan: L2GroundingPlan,
        conditions: L2Conditions,
        *,
        time_range: TimeRange | None,
        user_id: str | None,
    ) -> _L2ChannelResults:
        temporal_bounds = governed_temporal_bounds(time_range)
        claim_store = GovernedL2RecallView(
            self._store,
            context_scope=plan.context_scope,
            effective_at=temporal_bounds.effective_at,
            effective_range=temporal_bounds.effective_range,
            include_relationship_history=temporal_bounds.include_history,
        )
        bound_subject = bool(plan.subject_candidates) and plan.fact_abstention_reason is None
        knowledge_task = (
            retrieve_knowledge(
                plan,
                claim_store,
                embedding_service=self._embedding_service,
                edge_vector_index=self._edge_vector_index,
                l1_store=self._l1_store,
                user_id=user_id,
                limit=conditions.limit,
            )
            if conditions.include_relationships and bound_subject
            else _empty_list()
        )

        assertion_retrieval_trace: dict[str, Any] = {}
        assertion_task = (
            retrieve_assertions(
                plan,
                claim_store,
                limit=conditions.limit,
                config=self._config,
                trace=assertion_retrieval_trace,
                # A scoped search verifies full lineage after local ranking.
                llm_provider_bridge=None if current_retained_scope() else self._llm_provider_bridge,
            )
            if conditions.include_assertions and (bound_subject or plan.literal_owner_id)
            else _empty_list()
        )

        snapshot_task = (
            retrieve_snapshots(
                plan,
                self._store,
            )
            if conditions.include_tom_snapshot and bound_subject
            else _empty_list()
        )

        episode_task = (
            retrieve_episodes(
                plan,
                self._store,
                limit=conditions.limit,
            )
            if conditions.include_episodes
            else _empty_list()
        )

        experience_task = (
            retrieve_experiences(
                plan,
                self._store,
                owner=user_id,
                limit=conditions.limit,
            )
            if conditions.include_experiences
            else _empty_list()
        )

        knowledge_edges, assertions, snapshots, episodes, experiences = await asyncio.gather(
            knowledge_task,
            assertion_task,
            snapshot_task,
            episode_task,
            experience_task,
        )

        return _L2ChannelResults(
            knowledge_edges=knowledge_edges,
            assertions=assertions,
            snapshots=snapshots,
            episodes=(
                _merge_experience_source_episodes(episodes, experiences)
                if conditions.include_episodes
                else []
            ),
            experiences=experiences,
            assertion_retrieval_trace=assertion_retrieval_trace,
        )


async def _empty_list() -> list[dict[str, Any]]:
    return []


def _build_query_results(
    projected: dict[str, Any],
    experiences: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "entity_cards": projected.get("entity_cards", []),
        "relationships": projected.get("relationships", []),
        "assertions": projected.get("assertions", []),
        "episodes": projected.get("episodes", []),
        "experiences": experiences,
        "state_facts": projected.get("state_facts", []),
        "state_history": projected.get("state_history", []),
    }


def _build_execution_trace(
    plan: L2GroundingPlan,
    channels: _L2ChannelResults,
    candidates: list[Any],
    results: dict[str, Any],
) -> dict[str, Any]:
    return {
        "grounding_plan": _build_grounding_plan_trace(plan),
        "channel_counts": {
            "knowledge_edges": len(channels.knowledge_edges),
            "assertions": len(channels.assertions),
            "snapshots": len(channels.snapshots),
            "episodes": len(channels.episodes),
            "experiences": len(channels.experiences),
        },
        "assertion_retrieval": channels.assertion_retrieval_trace,
        "fusion_candidate_count": len(candidates),
        "output_counts": {
            "entity_cards": len(results["entity_cards"]),
            "relationships": len(results["relationships"]),
            "assertions": len(results["assertions"]),
            "episodes": len(results["episodes"]),
            "experiences": len(results["experiences"]),
            "state_history": len(results["state_history"]),
        },
    }


def _merge_experience_source_episodes(
    episodes: list[dict[str, Any]],
    experiences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged = list(episodes)
    seen = {str(ep.get("episode_id") or "") for ep in merged}
    for experience in experiences:
        for source_episode in experience.get("source_episodes") or []:
            episode_id = str(source_episode.get("episode_id") or "")
            if not episode_id or episode_id in seen:
                continue
            episode = dict(source_episode)
            episode["_candidate_kind"] = "episode"
            episode["_from_experience_id"] = experience.get("experience_id")
            merged.append(episode)
            seen.add(episode_id)
    return merged


def _build_grounding_plan_trace(plan: L2GroundingPlan) -> dict[str, Any]:
    """Build the grounding-plan slice of the L2 retrieval trace dict.

    Kept as a small helper so the dict shape is easy to unit-test without
    spinning up a full retriever. The output must remain stable: external
    log consumers grep these keys.
    """
    return {
        "query_kind": plan.query_kind,
        "subject_scope": plan.subject_scope,
        "fact_abstention_reason": plan.fact_abstention_reason,
        "answer_kind": plan.answer_kind,
        "predicate_family": plan.predicate_family,
        "confidence": plan.confidence,
        "temporal_mode": plan.temporal_context.mode,
        "subject_count": len(plan.subject_candidates),
        "object_count": len(plan.object_candidates),
        "predicate_count": len(plan.predicate_candidates),
        "allowed_evidence_classes": (
            sorted(plan.allowed_evidence_classes) if plan.allowed_evidence_classes else None
        ),
        "evidence_focus_source": plan.evidence_focus_source,
        "predicate_source": plan.predicate_source,
        "subject_entity_ids": list(plan.subject_entity_ids),
        "object_entity_ids": list(plan.object_entity_ids),
    }


__all__ = ["L2Handler"]
