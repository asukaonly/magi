"""Entity resolution operations for L2 hybrid retrieval."""

from __future__ import annotations

from .grounding import GroundedEntityCandidate, mentions_literal_name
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
) -> dict[str, GroundedEntityCandidate]:
    """Bind each literal role name to a unique catalog identity, independently of answer type."""
    frame = conditions.semantic_frame
    if catalog is None or frame is None:
        return {}
    query = conditions.original_query or conditions.content_query
    matches: dict[str, str] = {}
    for name in dict.fromkeys([*frame.subject_mentions, *frame.object_mentions]):
        if not mentions_literal_name(query, name):
            continue
        result = await catalog.resolve_alias(name)
        if result["decision"] == "match":
            matches[name] = result["entity_id"]
    if not matches:
        return {}
    rows = await catalog.list_entities(entity_ids=list(dict.fromkeys(matches.values())), limit=None)
    types = {row["entity_id"]: row["entity_type"] for row in rows}
    return {
        name: GroundedEntityCandidate(
            entity_id=entity_id, entity_type=types[entity_id], surface=name, score=1.0, source="alias",
        )
        for name, entity_id in matches.items() if entity_id in types
    }
