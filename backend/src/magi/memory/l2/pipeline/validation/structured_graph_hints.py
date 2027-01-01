"""Structured graph candidate conversion for L2 extraction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from magi.memory.l2.pipeline.utils import ProjectionValues

from ....event_contracts import MemoryEvent
from ....evidence import EvidenceClassification
from ...entities.identity import entity_hint_id, normalized_entity_name, resolve_subject_ref, user_entity_id
from ...entities.source_roles import CONTENT_ROLES, source_roles
from ...extraction_profiles import ExtractionProfile
from ...models import L2BatchEvent, StructuredGraphHint
from ...ontology import validate_graph_shape
from .passive_hint_guard import is_admissible_passive_structured_hint, is_passive_external_activity
from .structured_hint_common import (
    _STRUCTURED_GRAPH_HINT_DIRECT_FACT_KINDS,
    _STRUCTURED_GRAPH_HINT_DIRECT_ORIGIN_MODES,
    _STRUCTURED_GRAPH_HINT_FOLLOWS_PAGE_KINDS,
)

_PREFERENCE_PREDICATES = {"LIKES", "DISLIKES", "INTERESTED_IN"}


@dataclass(frozen=True, slots=True)
class _StructuredGraphHintShape:
    hint: StructuredGraphHint
    object_type: str
    predicate: str
    fact_kind: str


@dataclass(frozen=True, slots=True)
class _StructuredGraphHintEndpoints:
    subject_id: str
    object_id: str


@dataclass(eq=False)
class StructuredGraphHints:
    """Convert source-owned structured graph hints into deterministic candidates."""

    values: ProjectionValues

    def build_structured_graph_candidates(
        self,
        *,
        event: MemoryEvent,
        profile: ExtractionProfile,
        policy: Any,
        evidence_event_ids: list[str],
        catalog_name_index: dict[str, str],
        classification: EvidenceClassification | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Convert source-owned structured graph hints into deterministic graph candidates."""
        if not self._allows_structured_graph_candidates(profile=profile, policy=policy):
            return [], 0

        raw_hints = self._structured_graph_hint_payloads(event)
        if not raw_hints:
            return [], 0

        prepared: list[dict[str, Any]] = []
        rejected_count = 0
        for raw_hint in raw_hints:
            if not isinstance(raw_hint, dict):
                continue
            candidate = self._build_structured_graph_candidate(
                raw_hint=raw_hint,
                event=event,
                profile=profile,
                evidence_event_ids=evidence_event_ids,
                catalog_name_index=catalog_name_index,
                classification=classification,
            )
            if candidate is None:
                rejected_count += 1
                continue
            prepared.append(candidate)
        return prepared, rejected_count

    @staticmethod
    def _allows_structured_graph_candidates(*, profile: ExtractionProfile, policy: Any) -> bool:
        return bool(
            policy.allow_graph_write and profile.allow_graph and policy.graph_scope == "full"
        )

    @staticmethod
    def _structured_graph_hint_payloads(event: MemoryEvent) -> list[Any]:
        metadata_json = event.metadata_json
        if not isinstance(metadata_json, dict):
            return []
        raw_hints = metadata_json.get("structured_graph_hints")
        if not isinstance(raw_hints, list):
            return []
        return raw_hints

    def _build_structured_graph_candidate(
        self,
        *,
        raw_hint: dict[str, Any],
        event: MemoryEvent,
        profile: ExtractionProfile,
        evidence_event_ids: list[str],
        catalog_name_index: dict[str, str],
        classification: EvidenceClassification | None,
    ) -> dict[str, Any] | None:
        shape = structured_graph_hint_shape(raw_hint=raw_hint, event=event, profile=profile, values=self.values)
        if shape is None:
            return None
        endpoints = self._structured_graph_hint_endpoints(
            event=event,
            shape=shape,
            catalog_name_index=catalog_name_index,
        )
        if endpoints is None:
            return None
        if shape.predicate in _PREFERENCE_PREDICATES and endpoints.subject_id == endpoints.object_id:
            return None
        return self._structured_graph_candidate_payload(
            event=event,
            shape=shape,
            endpoints=endpoints,
            evidence_event_ids=evidence_event_ids,
            classification=classification,
        )

    def _structured_graph_hint_endpoints(
        self,
        *,
        event: MemoryEvent,
        shape: _StructuredGraphHintShape,
        catalog_name_index: dict[str, str],
    ) -> _StructuredGraphHintEndpoints | None:
        hint = shape.hint
        owner = user_entity_id(event.user_id)
        subject_id = resolve_subject_ref(hint.subject_ref, hint.subject_type, owner)
        if subject_id and subject_id != owner:
            subject_id = self._source_identity(event, subject_id, hint.subject_type, catalog_name_index)
            if subject_id:
                subject_id = resolve_subject_ref(subject_id, hint.subject_type, owner)
        object_id = self._source_identity(event, hint.object_ref, shape.object_type, catalog_name_index)
        if not subject_id or not object_id:
            return None
        return _StructuredGraphHintEndpoints(subject_id=subject_id, object_id=object_id)

    def _source_identity(
        self, event: MemoryEvent, ref: str, kind: str | None, index: dict[str, str],
    ) -> str | None:
        """Use the source's registered identity or an exact unambiguous catalog reference."""
        key = normalized_entity_name(ref)
        matches = {
            entity_hint_id(hint, source=event.source, event_id=event.event_id, source_ordinal=ordinal)
            for ordinal, hint in enumerate((event.metadata_json or {}).get("structured_entity_hints") or [])
            if isinstance(hint, dict)
            and self.values.normalize_entity_type(hint.get("entity_type")) == self.values.normalize_entity_type(kind)
            and key in {
                normalized_entity_name(str(hint.get("mention_text") or "")),
                normalized_entity_name(str(hint.get("canonical_name_hint") or "")),
            }
        }
        if not matches:
            return index.get(ref.strip().casefold())
        if len(matches) != 1:
            return None
        candidate = matches.pop()
        return candidate if index.get(candidate.casefold()) == candidate else None

    def _structured_graph_candidate_payload(
        self,
        *,
        event: MemoryEvent,
        shape: _StructuredGraphHintShape,
        endpoints: _StructuredGraphHintEndpoints,
        evidence_event_ids: list[str],
        classification: EvidenceClassification | None,
    ) -> dict[str, Any]:
        return {
            "subject_id": endpoints.subject_id,
            "subject_type": self.values.non_empty_text(shape.hint.subject_type) or "user",
            "predicate": shape.predicate,
            "object_id": endpoints.object_id,
            "object_type": shape.object_type,
            "fact_kind": shape.fact_kind,
            "evidence_event_ids": evidence_event_ids or [event.event_id],
            "confidence": float(
                shape.hint.confidence if shape.hint.confidence is not None else 1.0
            ),
            "observed_at": event.timestamp,
            "source_type": event.source,
            "extraction_method": "structured_hint",
            "evidence_class": (
                classification.evidence_class if classification is not None else None
            ),
        }


def structured_graph_hint_shape(
    *,
    raw_hint: dict[str, Any],
    event: MemoryEvent | L2BatchEvent,
    values: ProjectionValues,
    profile: ExtractionProfile | None,
) -> _StructuredGraphHintShape | None:
    try:
        hint = StructuredGraphHint.from_dict(raw_hint)
    except (TypeError, ValueError):
        return None
    if not hint.subject_ref.strip() or not hint.object_ref.strip():
        return None
    if is_passive_external_activity(event) and not _admissible_passive_endpoints(event, hint, values):
        return None
    object_type = values.normalize_entity_type(hint.object_type)
    predicate = values.normalize_predicate(hint.predicate)
    fact_kind = values.non_empty_text(hint.fact_kind) or "explicit_fact"
    if not object_type or not predicate:
        return None
    if fact_kind not in _STRUCTURED_GRAPH_HINT_DIRECT_FACT_KINDS:
        return None
    origin = values.normalize_structured_graph_hint_origin_mode(hint.origin_mode)
    if origin not in _STRUCTURED_GRAPH_HINT_DIRECT_ORIGIN_MODES:
        return None
    if predicate in _PREFERENCE_PREDICATES and (origin != "source_explicit" or fact_kind == "public_topology"):
        return None
    if predicate == "FOLLOWS" and fact_kind == "interaction_evidence":
        page_kind = values.normalize_structured_graph_hint_page_kind(hint.attributes)
        if page_kind not in _STRUCTURED_GRAPH_HINT_FOLLOWS_PAGE_KINDS:
            return None
    if profile is not None and object_type not in profile.effective_structured_allowed_entity_types:
        return None
    if profile is not None and predicate not in profile.effective_structured_allowed_predicates:
        return None
    is_valid, _ = validate_graph_shape(predicate=predicate, object_type=object_type)
    if not is_valid:
        return None
    return _StructuredGraphHintShape(
        hint=hint,
        object_type=object_type,
        predicate=predicate,
        fact_kind=fact_kind,
    )


def _admissible_passive_endpoints(
    event: MemoryEvent | L2BatchEvent, graph: StructuredGraphHint, values: ProjectionValues,
) -> bool:
    raw = (event.metadata_json or {}).get("structured_entity_hints")
    hints = raw if isinstance(raw, list) else []
    for ref, kind in ((graph.subject_ref, graph.subject_type), (graph.object_ref, graph.object_type)):
        surfaces = {ref}
        prefix, separator, display = ref.partition(":")
        identified = bool(separator and display and prefix.replace("_", "").replace("-", "").isalnum())
        if identified:
            surfaces.add(display)
        ref_key = normalized_entity_name(ref)
        endpoint_type = values.normalize_entity_type(kind)
        roles: set[str] = set()
        for ordinal, hint in enumerate(hints):
            if not isinstance(hint, dict) or values.normalize_entity_type(hint.get("entity_type")) != endpoint_type:
                continue
            mention = str(hint.get("mention_text") or "")
            canonical = str(hint.get("canonical_name_hint") or mention)
            entity_id = entity_hint_id(hint, source=event.source, event_id=event.event_id, source_ordinal=ordinal)
            if ref_key in {normalized_entity_name(s) for s in (mention, canonical, entity_id)}:
                roles.update(source_roles(hint))
                identified |= bool(str(hint.get("source_entity_key") or "").strip()) or ref == entity_id
                surfaces.update((mention, canonical))
        if not identified and roles.isdisjoint(CONTENT_ROLES):
            return False
        if not all(is_admissible_passive_structured_hint(s, roles=frozenset(roles)) for s in surfaces):
            return False
    return True
