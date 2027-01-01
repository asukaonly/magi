"""Execute typed graph hops with scoped hard and soft evidence."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional

from .soft_edges import SEMANTIC_EDGE_PREDICATE


@dataclass(frozen=True)
class HopSpec:
    """One hop's edge selector: which predicates/types define this hop's answer."""

    predicates: tuple[str, ...] = ()
    object_types: tuple[str, ...] = ()
    include_soft_edges: bool = False


@dataclass
class TraversalPlan:
    """Graph traversal parameters supplied by the grounding layer."""

    seed_entity_ids: list[str] = field(default_factory=list)
    hop1: HopSpec = field(default_factory=HopSpec)
    hop2: Optional[HopSpec] = None
    max_hops: int = 1
    limit: int = 20


__all__ = ["HopSpec", "TraversalPlan", "execute_graph_traversal", "target_side"]

MIN_HARD_RESULTS = 3
MAX_BRIDGES = 5


async def execute_graph_traversal(
    traversal: TraversalPlan,
    store: Any,
    *,
    relation_direction: str = "outgoing",
    temporal_clause: Optional[tuple[str, list[Any]]] = None,
    evidence_classes: Optional[list[str]] = None,
    candidate_object_ids: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Read only edges anchored to the requested subjects and direction."""
    if not traversal.seed_entity_ids:
        return []
    predicates = list(traversal.hop1.predicates) or None
    types = list(traversal.hop1.object_types) or None
    if candidate_object_ids is not None:
        hard_edges = await _fetch_candidate_object_edges(
            traversal, store,
            predicates=predicates,
            candidate_object_ids=candidate_object_ids,
            relation_direction=relation_direction,
            temporal_clause=temporal_clause,
            evidence_classes=evidence_classes,
        )
    elif predicates or types:
        hard_edges = await _batch_fetch_edges(
            store,
            entity_ids=traversal.seed_entity_ids,
            direction=relation_direction,
            predicates=predicates,
            # Storage filters physical objects. Incoming targets are physical subjects.
            object_types=types if relation_direction == "outgoing" else None,
            limit=traversal.limit,
            temporal_clause=temporal_clause,
            evidence_classes=evidence_classes,
        )
    else:
        hard_edges = []

    if candidate_object_ids is None and traversal.hop1.include_soft_edges and len(hard_edges) < MIN_HARD_RESULTS:
        hard_edges.extend(
            await _fetch_hop1_soft_edges(
                traversal,
                store,
                relation_direction=relation_direction,
                temporal_clause=temporal_clause,
            )
        )

    if traversal.max_hops >= 2 and traversal.hop2 and hard_edges:
        hard_edges.extend(await _fetch_hop2_edges(traversal, store, hard_edges, relation_direction))

    return hard_edges


async def _fetch_candidate_object_edges(
    traversal: TraversalPlan,
    store: Any,
    *,
    predicates: list[str] | None,
    candidate_object_ids: list[str],
    relation_direction: str,
    temporal_clause: Optional[tuple[str, list[Any]]],
    evidence_classes: Optional[list[str]],
) -> list[dict[str, Any]]:
    """Read exact pairs in physical storage order, batching all sources per destination."""
    pairs = []
    if relation_direction in {"outgoing", "both"}:
        pairs.append((traversal.seed_entity_ids, candidate_object_ids))
    if relation_direction in {"incoming", "both"}:
        pairs.append((candidate_object_ids, traversal.seed_entity_ids))

    edges: list[dict[str, Any]] = []
    for sources, destinations in pairs:
        for destination in destinations:
            rows = await store.batch_get_relationships(
                entity_ids=sources, direction="outgoing", target_object_id=destination,
                predicates=predicates, status_filters=["active"],
                temporal_clause=temporal_clause, evidence_classes=evidence_classes,
                limit_per_entity=traversal.limit,
            )
            edges.extend(_flatten_batch_result(rows))
    return edges


def target_side(
    edge: dict[str, Any], seeds: list[str], direction: str,
) -> Literal["object", "subject"] | None:
    """Identify the endpoint opposite a verified query subject."""
    if direction in {"outgoing", "both"} and edge.get("subject_id") in seeds:
        return "object"
    if direction in {"incoming", "both"} and edge.get("object_id") in seeds:
        return "subject"
    return None


async def _fetch_hop1_soft_edges(
    traversal: TraversalPlan,
    store: Any,
    *,
    relation_direction: str,
    temporal_clause: Optional[tuple[str, list[Any]]],
) -> list[dict[str, Any]]:
    # RFC #65 P2: evidence_classes intentionally NOT forwarded. Co-occurrence
    # edges are mostly observed / lack evidence_class; forwarding
    # USER_SELF_REPORT would filter them all out.
    return await _batch_fetch_edges(
        store,
        entity_ids=traversal.seed_entity_ids,
        direction=relation_direction,
        predicates=[SEMANTIC_EDGE_PREDICATE],
        object_types=None,
        limit=traversal.limit,
        temporal_clause=temporal_clause,
        evidence_classes=None,
    )


async def _fetch_hop2_edges(
    traversal: TraversalPlan,
    store: Any,
    hop1_edges: list[dict[str, Any]],
    direction: str,
) -> list[dict[str, Any]]:
    """Start the second hop at the endpoint opposite each requested subject."""
    bridge_ids = list(dict.fromkeys(
        edge[f"{side}_id"] for edge in hop1_edges
        if (side := target_side(edge, traversal.seed_entity_ids, direction)) and edge.get(f"{side}_id")
    ))[:MAX_BRIDGES]
    if not bridge_ids:
        return []

    hop2 = traversal.hop2
    if hop2 is None:
        return []

    hop2_types = list(hop2.object_types) or None
    results = await _batch_fetch_edges(
        store,
        entity_ids=bridge_ids,
        direction="outgoing",
        predicates=None,
        object_types=hop2_types,
        limit=traversal.limit,
        evidence_classes=None,
        include_temporal_clause=False,
    )
    if hop2.include_soft_edges:
        results += await _batch_fetch_edges(
            store,
            entity_ids=bridge_ids,
            direction="outgoing",
            predicates=[SEMANTIC_EDGE_PREDICATE],
            object_types=hop2_types,
            limit=traversal.limit,
            evidence_classes=None,
            include_temporal_clause=False,
        )

    for edge in results:
        edge["_hop"] = 2
    return results


async def _batch_fetch_edges(
    store: Any,
    *,
    entity_ids: list[str],
    direction: str,
    predicates: Optional[list[str]],
    object_types: Optional[list[str]],
    limit: int,
    temporal_clause: Optional[tuple[str, list[Any]]] = None,
    evidence_classes: Optional[list[str]] = None,
    include_temporal_clause: bool = True,
) -> list[dict[str, Any]]:
    kwargs: dict[str, Any] = {
        "entity_ids": entity_ids,
        "direction": direction,
        "status_filters": ["active"],
        "predicates": predicates,
        "object_types": object_types,
        "limit_per_entity": limit,
        "evidence_classes": evidence_classes,
    }
    if include_temporal_clause:
        kwargs["temporal_clause"] = temporal_clause
    batch_result = await store.batch_get_relationships(**kwargs)
    return _flatten_batch_result(batch_result)


def _flatten_batch_result(batch_result: dict[Any, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    edges: list[dict[str, Any]] = []
    for rels in batch_result.values():
        edges.extend(rels)
    return edges
