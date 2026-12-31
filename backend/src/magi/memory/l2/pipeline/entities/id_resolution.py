"""Catalog identity allocation for grounded Phase 1 decisions."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Optional

from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues

from .....core.logger import get_logger
from ...entities.identity import allocate_entity_id
from ...entity_names import valid_entity_name
from ...models import L2ProjectionLease

logger = get_logger(__name__)


@dataclass(eq=False)
class EntityIdentifier:
    """Preserve explicit identities and allocate new catalog records."""

    state: PipelineState
    values: ProjectionValues

    async def prefer_existing_same_name_entity(
        self,
        *,
        proposed_entity_id: str | None,
        canonical_name: str,
        entity_type: str | None,
        mention_text: str,
        confidence: float,
        source_event_ids: Iterable[str],
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> str | None:
        """Preserve an explicitly resolved identity; a shared label is not a merge key."""
        if not proposed_entity_id or self.state.entity_catalog is None:
            return None
        rows = await self.state.entity_catalog.list_entities(entity_ids=[proposed_entity_id], limit=1)
        return str(rows[0]["entity_id"]) if rows else None

    async def finalize_unresolved_entity(
        self,
        *,
        mention: dict[str, Any],
        entity_type: Optional[str],
        mention_text: str,
        mention_confidence: float,
        source_event_ids: Iterable[str],
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> tuple[Optional[str], Optional[float]]:
        """Allocate a new identity only after a concrete new-entity decision."""
        assert self.state.entity_catalog is not None

        canonical_name = self.values.non_empty_text(mention.get("canonical_name_hint")) or mention_text
        if not entity_type or mention_confidence < 0.9:
            return (None, mention_confidence if mention_confidence > 0.0 else None)

        existing_by_name = await self.state.entity_catalog.find_by_canonical_name(canonical_name)
        if existing_by_name and mention.get("is_new") is False:
            return None, mention_confidence
        raw_allocation_key = mention.get("allocation_key")
        allocation_key = raw_allocation_key.strip() if isinstance(raw_allocation_key, str) else None
        entity_id = allocate_entity_id()
        entity_id = await self.state.entity_catalog.upsert_entity(
            entity_id=entity_id,
            canonical_name=canonical_name,
            entity_type=entity_type,
            source_event_ids=source_event_ids,
            projection_leases=projection_leases,
            source_namespace="l2:allocation" if allocation_key else None,
            source_key=allocation_key,
        )
        await self.state.entity_catalog.add_alias(
            entity_id=entity_id,
            alias_text=mention_text,
            confidence=min(max(mention_confidence, 0.9), 0.99),
            source_event_ids=source_event_ids,
            projection_leases=projection_leases,
        )
        for alias in mention.get("alias_signals", []):
            alias_text = self.values.non_empty_text(alias)
            if not alias_text:
                continue
            if not valid_entity_name(alias_text):
                logger.debug(
                    "L2 alias rejected by validation",
                    alias_text=alias_text,
                    canonical_name=canonical_name,
                    entity_type=entity_type,
                    entity_id=entity_id,
                )
                continue
            existing_names = await self.state.entity_catalog.find_by_canonical_name(alias_text)
            existing_alias = await self.state.entity_catalog.resolve_alias(alias_text, entity_type=None)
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
            await self.state.entity_catalog.add_alias(
                entity_id=entity_id,
                alias_text=alias_text,
                confidence=min(max(mention_confidence, 0.85), 0.95),
                source_event_ids=source_event_ids,
                projection_leases=projection_leases,
            )
        return (entity_id, mention_confidence)
