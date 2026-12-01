"""Persistence helpers for L2Pipeline extraction outputs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from magi.memory.l2.pipeline.state import PipelineState

from ....core.logger import get_logger
from ...event_contracts import MemoryEvent
from ..claims.outcomes import ClaimTargetOutcomeContext
from ..models import L2ProjectionLease

logger = get_logger(__name__)


def _public_projection_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in candidate.items() if not key.startswith("_")}


@dataclass(eq=False)
class ProjectionWriter:
    """Write prepared graph, facet, assertion, and contradiction outputs."""

    state: PipelineState

    async def direct_write_graph_candidates(
        self,
        *,
        event: MemoryEvent,
        candidates: list[dict[str, Any]],
        projection_leases: list[L2ProjectionLease],
    ) -> int:
        count = await self._upsert_knowledge_edges(
            candidates,
            projection_leases=projection_leases,
        )
        if count > 0:
            logger.debug(
                "L2 structured hints direct-written before Phase 1",
                event_id=event.event_id,
                direct_write_count=count,
            )
        return count

    async def _upsert_knowledge_edges(
        self,
        candidates: list[dict[str, Any]],
        *,
        projection_leases: list[L2ProjectionLease],
    ) -> int:
        if not candidates or self.state.cognition_store is None:
            return 0

        edge_writes = [_public_projection_candidate(candidate) for candidate in candidates]
        triple_ids = await self.state.cognition_store.upsert_knowledge_edges(
            edge_writes,
            projection_leases=projection_leases,
        )
        return len(triple_ids)

    async def _upsert_knowledge_edges_with_outcomes(
        self,
        candidates: list[dict[str, Any]],
        *,
        attempt_key: str,
        route_contract_version: int,
        projection_leases: list[L2ProjectionLease],
    ) -> int:
        if not candidates or self.state.cognition_store is None:
            return 0

        count = 0
        for candidate in candidates:
            claim_id = str(candidate.get("_claim_id") or "").strip()
            if not claim_id:
                raise ValueError("graph projection candidate is missing its supporting Claim")
            receipt = await self.state.cognition_store.upsert_knowledge_edge_with_receipt(
                _public_projection_candidate(candidate),
                claim_outcome_context=ClaimTargetOutcomeContext.for_claim(
                    claim_id=claim_id,
                    attempt_key=attempt_key,
                    route_contract_version=route_contract_version,
                ),
                projection_leases=projection_leases,
            )
            persisted = bool(receipt.get("persisted"))
            if persisted:
                count += 1
        return count

    async def upsert_entity_facets(
        self,
        candidates: list[dict[str, Any]],
        *,
        projection_leases: list[L2ProjectionLease],
    ) -> int:
        if not candidates or self.state.cognition_store is None:
            return 0

        count = 0
        for candidate in candidates:
            await self.state.cognition_store.upsert_entity_facet(
                **candidate,
                projection_leases=projection_leases,
            )
            count += 1
        return count

    async def persist_extraction_outputs(
        self,
        *,
        graph_candidates: list[dict[str, Any]],
        direct_write_candidates: list[dict[str, Any]],
        facet_candidates: list[dict[str, Any]],
        assertion_candidates: list[dict[str, Any]],
        contradiction_hints: list[Any],
        attempt_key: str,
        route_contract_version: int,
        projection_leases: list[L2ProjectionLease],
    ) -> tuple[int, int, int]:
        if self.state.cognition_store is None:
            return (0, 0, 0)

        persist_entity_ids = sorted(
            {
                str(candidate.get("subject_id", ""))
                for candidate in graph_candidates + direct_write_candidates
                if candidate.get("subject_id")
            }
            | {
                str(candidate.get("object_id", ""))
                for candidate in graph_candidates + direct_write_candidates
                if candidate.get("object_id")
            }
            | {
                str(candidate.get("entity_id", ""))
                for candidate in assertion_candidates
                if candidate.get("entity_id")
            }
        )
        entity_locks = await self.state.acquire_entity_locks(persist_entity_ids)
        try:
            relation_count = await self._upsert_knowledge_edges_with_outcomes(
                graph_candidates,
                attempt_key=attempt_key,
                route_contract_version=route_contract_version,
                projection_leases=projection_leases,
            )
            facet_count = await self.upsert_entity_facets(
                facet_candidates,
                projection_leases=projection_leases,
            )

            assertion_count = 0
            for candidate in assertion_candidates:
                supporting_claim_ids = tuple(
                    dict.fromkeys(
                        normalized_claim_id
                        for claim_id in candidate.get("supporting_claim_ids", [])
                        if (normalized_claim_id := str(claim_id or "").strip())
                    )
                )
                if not supporting_claim_ids:
                    raise ValueError(
                        "assertion projection candidate is missing its supporting Claims"
                    )
                receipt = await self.state.cognition_store.upsert_assertion_candidate_with_receipt(
                    candidate,
                    claim_outcome_context=ClaimTargetOutcomeContext(
                        claim_ids=supporting_claim_ids,
                        attempt_key=attempt_key,
                        route_contract_version=route_contract_version,
                    ),
                    projection_leases=projection_leases,
                )
                persisted = bool(receipt.get("persisted"))
                if persisted:
                    assertion_count += 1

            for hint in contradiction_hints:
                await self.state.cognition_store.apply_contradiction_hint(
                    hint,
                    projection_leases=projection_leases,
                )
        finally:
            for lock in entity_locks:
                lock.release()

        return (relation_count, facet_count, assertion_count)
