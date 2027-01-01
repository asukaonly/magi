"""Normalization and grounding shared by L2 projections."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Optional, cast

from magi.memory.l2.pipeline.state import PipelineState

from ..ontology_aliases import canonicalize_predicate


@dataclass(eq=False)
class ProjectionValues:
    """Own stat bucket, normalization, and canonical ID helpers."""

    state: PipelineState

    def increment_bucket(self, bucket: dict[str, int], key: str | None) -> None:
        if not key:
            return
        bucket[key] = int(bucket.get(key, 0)) + 1

    def normalize_entity_type(self, raw_value: Any) -> Optional[str]:
        text = self.non_empty_text(raw_value)
        if text is None:
            return None
        from ..ontology import ENTITY_TYPE_REGISTRY, normalize_entity_type

        normalized = normalize_entity_type(text)
        return normalized if normalized in ENTITY_TYPE_REGISTRY else None

    def normalize_predicate(self, raw_value: Any) -> Optional[str]:
        text = self.non_empty_text(raw_value)
        if not text:
            return None
        return cast(str | None, canonicalize_predicate(text))

    def normalize_structured_graph_hint_origin_mode(self, raw_value: Any) -> str:
        return str(self.non_empty_text(raw_value) or "source_structured").casefold()

    def normalize_structured_graph_hint_page_kind(
        self, attributes: dict[str, Any] | None
    ) -> str | None:
        if not isinstance(attributes, dict):
            return None
        return str(self.non_empty_text(attributes.get("page_kind")) or "").casefold() or None

    def extract_structured_graph_hint_facets(
        self,
        attributes: dict[str, Any] | None,
    ) -> list[tuple[str, str]]:
        if not isinstance(attributes, dict):
            return []

        raw_values: list[str] = []
        direct_value = self.non_empty_text(attributes.get("category"))
        if direct_value:
            raw_values.append(direct_value)
        raw_categories = attributes.get("categories")
        if isinstance(raw_categories, list):
            raw_values.extend(str(item).strip() for item in raw_categories if str(item).strip())

        facets: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw_value in raw_values:
            normalized = str(raw_value).strip().casefold()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            facets.append(("category", normalized))
        return facets

    def build_concept_node(self, *, entity_type: str, normalized_surface: str) -> Optional[str]:
        surface = self.non_empty_text(normalized_surface)
        if not surface:
            return None
        slug = self._slugify(surface)
        return f"{entity_type}:{slug}"

    def _slugify(self, value: str) -> str:
        normalized = value.strip().casefold()
        slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")
        if slug:
            return slug
        return uuid.uuid5(uuid.NAMESPACE_URL, normalized).hex[:12]

    def non_empty_text(self, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    async def entity_type_from_id(self, entity_id: str) -> str:
        if entity_id.startswith("user:"):
            return "user"
        catalog = self.state.entity_catalog
        if catalog is not None:
            rows = await catalog.list_entities(entity_ids=[entity_id], limit=1)
            if rows:
                return str(rows[0]["entity_type"])
        return "other"
