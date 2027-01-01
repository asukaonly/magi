"""Entity resolution operations for L2 hybrid retrieval."""

from __future__ import annotations

from typing import Any

from .grounding import mentions_literal_name
from .models import L2Conditions, SemanticConstraint
from .protocols import EntityCatalogProtocol


async def resolve_graph_targets(
    conditions: L2Conditions, catalog: EntityCatalogProtocol | None,
) -> dict[SemanticConstraint, str]:
    """Resolve verbatim containment names separately from subjects and answer candidates."""
    frame = conditions.semantic_frame
    if catalog is None or frame is None:
        return {}
    targets: dict[SemanticConstraint, str] = {}
    query = conditions.original_query or conditions.content_query
    for constraint in frame.constraints:
        entity_type = constraint.target_entity_type
        if not entity_type or not mentions_literal_name(query, constraint.raw_value):
            continue
        result = await catalog.resolve_alias(constraint.raw_value, entity_type=entity_type)
        if result["decision"] == "match":
            targets[constraint] = result["entity_id"]
    return targets


async def resolve_entities(
    conditions: L2Conditions, catalog: EntityCatalogProtocol | None,
) -> list[dict[str, Any]]:
    """Resolve explicit references first, then use query text for unresolved mentions."""
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()

    for entity in conditions.entities or []:
        normalized = str(entity).strip()
        if not normalized:
            continue
        if ":" in normalized:
            entity_type, _, _ = normalized.partition(":")
            if normalized not in seen:
                resolved.append({"entity_id": normalized, "entity_type": entity_type or "entity", "match_source": "explicit"})
                seen.add(normalized)
            continue
        if catalog is None:
            continue
        matches = await catalog.resolve_query_entities(
            normalized,
            limit=5,
            entity_types=conditions.entity_types,
        )
        for match in matches:
            entity_id = str(match["entity_id"])
            if entity_id in seen:
                continue
            resolved.append({
                "entity_id": entity_id,
                "entity_type": str(match["entity_type"]),
                "canonical_name": str(match.get("canonical_name") or ""),
                "surface": normalized if match.get("match_source") != "vector" else "",
                "match_source": str(match.get("match_source") or "unknown"),
            })
            seen.add(entity_id)

    if resolved or catalog is None or not conditions.content_query:
        return resolved

    # For unknown self-scoped predicates, the object is unknown.  Avoid
    # resolving incidental query text into a hard relationship filter.
    if conditions.subject_hint == "self" and (
        not conditions.predicate_family
        or conditions.predicate_family == "unknown"
    ):
        return resolved

    query_matches = await catalog.resolve_query_entities(
        conditions.content_query,
        limit=max(conditions.limit, 5),
        entity_types=conditions.entity_types,
    )
    for match in query_matches:
        entity_id = str(match["entity_id"])
        if entity_id in seen:
            continue
        resolved.append({
            "entity_id": entity_id,
            "entity_type": str(match["entity_type"]),
            "canonical_name": str(match.get("canonical_name") or ""),
            "match_source": str(match.get("match_source") or "unknown"),
        })
        seen.add(entity_id)
    return resolved
