"""Endpoint resolution and preference guards for L2 graph validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from magi.memory.l2.pipeline.entities.helpers import EntityEvidence
from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues

from ....event_contracts import MemoryEvent
from ...models import ResolvedEntityMention

_PREFERENCE_PREDICATES = {"LIKES", "DISLIKES", "INTERESTED_IN"}


@dataclass(eq=False)
class GraphEndpointResolver:
    """Resolve graph endpoint references and reject unsafe preference edges."""

    entity_evidence: EntityEvidence
    state: PipelineState
    values: ProjectionValues

    def resolve_grounded_subject_id(self, *, event: MemoryEvent, subject_ref: str) -> str | None:
        ref = self.values.non_empty_text(subject_ref)
        if ref:
            if ref == "user:self":
                return self.entity_evidence.resolve_self_entity_id(event) or ref
            return ref
        return self.entity_evidence.resolve_self_entity_id(event)

    def resolve_grounded_object_id(
        self,
        *,
        raw_object_ref: Any,
        object_type: str,
        resolved_mentions: list[ResolvedEntityMention],
        catalog_name_index: dict[str, str] | None = None,
    ) -> str | None:
        object_ref = self.values.non_empty_text(raw_object_ref)
        if not object_ref:
            return None
        lookup_candidates = self._object_ref_lookup_candidates(
            object_ref=object_ref,
            object_type=object_type,
        )

        for candidate in lookup_candidates:
            mention_hit = self._lookup_resolved_mention(candidate, resolved_mentions)
            if mention_hit:
                return mention_hit

        for candidate in lookup_candidates:
            catalog_hit = self._lookup_catalog_index(candidate, catalog_name_index)
            if catalog_hit:
                return catalog_hit

        catalog_required = self._catalog_resolution_required(catalog_name_index)
        if ":" in object_ref:
            return None if catalog_required else object_ref

        fallback_surface = lookup_candidates[0] if lookup_candidates else object_ref
        if catalog_required:
            return None
        return self.values.build_concept_node(
            entity_type=object_type,
            normalized_surface=fallback_surface,
        )

    def should_reject_preference_graph_candidate(
        self,
        *,
        event: MemoryEvent,
        subject_id: str,
        predicate: str,
        object_id: str,
        object_type: str,
        raw_object_ref: str,
        evidence_text: str | None = None,
    ) -> bool:
        if self.values.is_address_preference_object(
            event_text=event.content,
            value=raw_object_ref,
        ):
            return True
        if predicate not in _PREFERENCE_PREDICATES:
            return False
        if self.values.looks_like_interrogative_preference_query(evidence_text if evidence_text is not None else event.content):
            return True
        if self.values.is_generic_preference_object_id(
            object_id
        ) or self.values.is_generic_preference_object_id(raw_object_ref):
            return True
        if self.values.is_self_like_preference_object(
            subject_id=subject_id, object_id=object_id, object_type=object_type
        ):
            return True
        return False

    def _catalog_resolution_required(self, catalog_name_index: dict[str, str] | None) -> bool:
        if catalog_name_index is None:
            return False
        return self.state.entity_catalog is not None

    def _object_ref_lookup_candidates(self, *, object_ref: str, object_type: str) -> list[str]:
        candidates: list[str] = []

        def add(value: str | None) -> None:
            text = str(value or "").strip()
            if text and text.casefold() not in {item.casefold() for item in candidates}:
                candidates.append(text)

        if ":" in object_ref:
            prefix, _, suffix = object_ref.partition(":")
            stripped_suffix = self._strip_redundant_type_prefix(
                value=suffix,
                object_type=object_type or prefix,
            )
            add(object_ref)
            add(suffix)
            add(stripped_suffix)
        else:
            stripped_ref = self._strip_redundant_type_prefix(
                value=object_ref,
                object_type=object_type,
            )
            add(stripped_ref)
            add(object_ref)
        return candidates

    def _strip_redundant_type_prefix(self, *, value: str, object_type: str) -> str:
        text = str(value or "").strip()
        normalized_type = str(object_type or "").strip().casefold()
        if not text or not normalized_type:
            return text
        for separator in ("-", "_", ":"):
            marker = f"{normalized_type}{separator}"
            if text.casefold().startswith(marker):
                return text[len(marker):].strip()
        return text

    def _lookup_resolved_mention(
        self,
        candidate: str,
        resolved_mentions: list[ResolvedEntityMention],
    ) -> str | None:
        candidate_casefold = candidate.casefold()
        matches: set[str] = set()
        for mention in resolved_mentions:
            resolved_entity_id = self.values.non_empty_text(mention.resolved_entity_id)
            if not resolved_entity_id:
                continue
            surfaces = {
                mention.mention_text.strip().casefold(),
                mention.normalized_surface.strip().casefold(),
                resolved_entity_id.casefold(),
            }
            if candidate_casefold in surfaces:
                matches.add(resolved_entity_id)
        return next(iter(matches)) if len(matches) == 1 else None

    def _lookup_catalog_index(
        self,
        candidate: str,
        catalog_name_index: dict[str, str] | None,
    ) -> str | None:
        if catalog_name_index is None:
            return None
        catalog_hit = catalog_name_index.get(candidate.casefold())
        return str(catalog_hit) if catalog_hit else None
