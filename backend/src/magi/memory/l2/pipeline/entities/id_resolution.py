"""Catalog identity allocation for grounded Phase 1 decisions."""

from __future__ import annotations

from collections.abc import Iterable

from .....core.logger import get_logger
from ...entities.catalog import L2EntityCatalog
from ...entities.identity import allocate_entity_id
from ...entity_names import valid_entity_name
from ...models import L2ProjectionLease

logger = get_logger(__name__)


async def allocate_identity(
    catalog: L2EntityCatalog,
    *,
    canonical_name: str,
    entity_type: str,
    allocation_key: str,
    confidence: float,
    source_event_ids: tuple[str, ...],
    projection_leases: tuple[L2ProjectionLease, ...],
    alias_signals: Iterable[str] = (),
) -> str:
    """Bind an approved new identity to its source decision, never to a name."""
    entity_id = await catalog.upsert_entity(
        entity_id=allocate_entity_id(),
        canonical_name=canonical_name,
        entity_type=entity_type,
        source_event_ids=source_event_ids,
        projection_leases=projection_leases,
        source_namespace="l2:allocation",
        source_key=allocation_key,
    )
    for alias_text in alias_signals:
        if not valid_entity_name(alias_text):
            logger.debug(
                "L2 alias rejected by validation",
                alias_text=alias_text,
                canonical_name=canonical_name,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            continue
        existing_names = await catalog.find_by_canonical_name(alias_text)
        existing_alias = await catalog.resolve_alias(alias_text, entity_type=None)
        if (
            any(row["entity_id"] != entity_id for row in existing_names)
            or (
                existing_alias.get("decision") == "match"
                and existing_alias.get("entity_id") != entity_id
            )
            or existing_alias.get("decision") == "ambiguous"
        ):
            logger.debug(
                "L2 alias conflicts with catalog identity",
                alias_text=alias_text,
                entity_id=entity_id,
            )
            continue
        await catalog.add_alias(
            entity_id=entity_id,
            alias_text=alias_text,
            confidence=min(confidence, 0.95),
            source_event_ids=source_event_ids,
            projection_leases=projection_leases,
        )
    return entity_id
