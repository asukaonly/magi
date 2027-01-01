"""L2 query grounding: deterministic resolution of user queries into structured retrieval plans."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, List, Literal, Optional

from ..l2.predicate_catalog import (
    expand_predicates_via_catalog,
    get_answer_kinds,
    get_family_predicates,
    get_spec,
)
from .l2_semantic_utils import predicates_for_semantic_frame
from .models import AssertionQuery, IntentDecision, L2Conditions, SemanticConstraint, TemporalContext


def named_fact_subject(decision: IntentDecision, mode: str) -> str | None:
    """Return an explicitly named fact subject when the query asks about its properties."""
    if mode not in {"exact_fact", "current_state"}:
        return None
    for plan in decision.plans:
        if not isinstance(plan.conditions, L2Conditions):
            continue
        frame = plan.conditions.semantic_frame
        if frame is None or frame.subject_scope != "explicit" or frame.subject_mode != "single":
            continue
        if frame.relation_shape != "single_fact" or len(frame.subject_mentions) != 1:
            continue
        return frame.subject_mentions[0].strip() or None
    return None


def mentions_literal_name(text: str, surface: str) -> bool:
    """Look for a literal name without matching an ASCII name inside a longer word."""
    name = " ".join(unicodedata.normalize("NFKC", surface).casefold().split())
    if not name or not any(c.isalnum() for c in name):
        return False
    body = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    left = r"(?<![a-z0-9_])" if name[0].isascii() and name[0].isalnum() else ""
    right = r"(?![a-z0-9_])" if name[-1].isascii() and name[-1].isalnum() else ""
    return re.search(left + re.escape(name) + right, body) is not None


def subject_event_ids(subject: str, events: list[dict[str, Any]], trace: dict[str, Any]) -> list[str]:
    """Bind an explicit subject independently of the selected values."""
    supported = set(trace.get("linked_subject_event_ids", ()))
    by_event: dict[str, list[list[int]]] = {}
    for detail in trace.get("fact_verification", {}).get("details", ()):
        if detail["relation"] in {"direct", "ambiguous"}:
            by_event.setdefault(detail["ref"], []).append(detail["value"])
    if latest := trace.get("latest_observation"):
        by_event.setdefault(latest["ref"], []).append(latest["value"])
    for event in events:
        key = event.get("event_id")
        if not key or key in supported:
            continue
        text = str(event.get("content") or "")
        for start, end in by_event.get(key, ()):
            text = text[:start] + "\0" * (end - start) + text[end:]
        if mentions_literal_name(text, subject):
            supported.add(key)
    return sorted(supported)


@dataclass
class GroundedEntityCandidate:
    """A resolved entity candidate with provenance."""
    entity_id: str
    entity_type: str
    surface: str
    score: float
    source: Literal["exact", "alias", "vector", "llm", "rule"] = "rule"


@dataclass
class GroundedPredicateCandidate:
    """A resolved predicate candidate with provenance."""
    predicate: str
    family: str | None = None
    score: float = 1.0
    source: Literal["alias", "family", "vector", "llm", "rule"] = "rule"


@dataclass
class GroundedConstraint:
    """A structured constraint from grounding."""
    field: str
    operator: str
    value: Any
    confidence: float = 1.0
    scope: Literal["target", "interaction"] = "target"


@dataclass
class L2GroundingPlan:
    """Fully grounded L2 retrieval plan.

    Built deterministically from L2Conditions + entity catalog + predicate catalog.
    No LLM call in the critical path.
    """
    query_kind: str = "unknown"
    content_query: str = ""
    original_query: str = ""
    assertion_query: AssertionQuery | None = None
    subject_candidates: List[GroundedEntityCandidate] = field(default_factory=list)
    object_candidates: List[GroundedEntityCandidate] = field(default_factory=list)
    predicate_candidates: List[GroundedPredicateCandidate] = field(default_factory=list)
    predicate_family: str | None = None
    answer_kind: str = "unknown"
    relation_direction: str = "outgoing"
    subject_scope: str = "none"
    fact_abstention_reason: str | None = None
    object_constraints: List[GroundedConstraint] = field(default_factory=list)
    temporal_context: TemporalContext = field(default_factory=TemporalContext)
    context_scope: dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.5
    allowed_evidence_classes: Optional[set[str]] = None
    evidence_focus_source: Optional[str] = None  # "llm" | "rule_heuristic" | "family_fallback" | None
    predicate_source: Optional[str] = None
    allow_soft_edges: bool = True  # RFC #65 P2
    hop2_target_type: Optional[str] = None  # RFC #65 P3

    @property
    def expanded_predicates(self) -> list[str]:
        """Return all candidate predicates expanded by synonym groups."""
        raw = [c.predicate for c in self.predicate_candidates]
        if not raw:
            return []
        return expand_predicates_via_catalog(raw)

    @property
    def subject_entity_ids(self) -> list[str]:
        return [c.entity_id for c in self.subject_candidates]

    @property
    def object_entity_ids(self) -> list[str]:
        return [c.entity_id for c in self.object_candidates]


# ---------------------------------------------------------------------------
# Grounding builder
# ---------------------------------------------------------------------------

_FAMILY_TO_QUERY_KIND: dict[str, str] = {
    "preference": "preference",
    "relationship": "exact_fact",
    "activity": "temporal_episode",
    "profile_fact": "exact_fact",
    "topology": "exact_fact",
}

_ANSWER_KIND_ALIASES: dict[str, str] = {
    "creator": "creator",
    "place": "place",
    "topic": "topic",
    "person": "person",
    "software": "software",
    "food": "preference",
    "media": "preference",
}


def build_grounding_plan(
    conditions: L2Conditions,
    *,
    resolved_entities: list[dict[str, Any]],
    resolved_targets: dict[SemanticConstraint, str] | None = None,
    user_id: str | None = None,
    time_range: Any | None = None,
) -> L2GroundingPlan:
    """Build an L2GroundingPlan deterministically from L2Conditions and catalog lookups.

    This is Phase 1 grounding: no LLM call, purely deterministic rules + catalog.
    """
    plan = L2GroundingPlan()
    plan.content_query = conditions.content_query
    plan.original_query = conditions.original_query
    if conditions.semantic_frame is not None:
        plan.assertion_query = conditions.semantic_frame.assertion_query
        if plan.assertion_query is not None and (
            conditions.semantic_frame.constraints or conditions.semantic_frame.object_mentions
        ):
            plan.assertion_query = replace(plan.assertion_query, value_scope="constrained")

    _ground_subjects(plan, conditions, resolved_entities, user_id)
    _ground_predicates(plan, conditions)
    plan.query_kind = _infer_query_kind(plan, conditions)
    plan.answer_kind = _infer_answer_kind(plan, conditions)
    declared_direction = conditions.relation_direction
    if declared_direction not in {"outgoing", "incoming", "both"} and conditions.semantic_frame:
        declared_direction = conditions.semantic_frame.relation_direction
    plan.relation_direction = (
        declared_direction if declared_direction in {"outgoing", "incoming", "both"} else "both"
    )
    _ground_object_constraints(plan, conditions, resolved_entities, resolved_targets or {})
    plan.fact_abstention_reason = _unresolved_role_reason(plan, conditions, resolved_entities, user_id)
    plan.temporal_context = _build_temporal_context(conditions, time_range)
    plan.context_scope = dict(conditions.context_scope or {})
    plan.confidence = _compute_plan_confidence(plan)
    plan.allowed_evidence_classes = conditions.allowed_evidence_classes
    plan.evidence_focus_source = conditions.evidence_focus_source
    plan.predicate_source = conditions.predicate_source
    plan.allow_soft_edges = conditions.allow_soft_edges
    plan.hop2_target_type = conditions.hop2_target_type

    return plan


def _unresolved_role_reason(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
    user_id: str | None,
) -> str | None:
    """A missing requested endpoint cannot widen a fact query to every entity."""
    frame = conditions.semantic_frame
    requested_subject = conditions.subject_hint in {"self", "explicit"} or (
        frame is not None and frame.subject_scope in {"self", "explicit", "multi"}
    )
    if not plan.subject_candidates and (user_id or requested_subject):
        return "unresolved_subject"
    if frame is None:
        return None
    if any(item.value is None for item in plan.object_constraints):
        return "unresolved_target"
    for mentions, selected, reason in (
        (frame.subject_mentions if frame.subject_scope != "self" else [], plan.subject_entity_ids, "unresolved_subject"),
        (frame.object_mentions, plan.object_entity_ids, "unresolved_object"),
    ):
        for mention in mentions:
            matched = {str(entity["entity_id"]) for entity in resolved_entities if _entity_matches_surface(entity, mention)}
            if len(matched) != 1 or not matched.issubset(selected):
                return reason
    return None


def _ground_subjects(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
    user_id: str | None,
) -> None:
    if _should_bind_self_subject(conditions, resolved_entities, user_id):
        plan.subject_scope = "self"
        plan.subject_candidates.append(GroundedEntityCandidate(
            entity_id=f"user:{user_id}",
            entity_type="person",
            surface="self",
            score=1.0,
            source="rule",
        ))
    elif _wants_multi_subject(conditions, resolved_entities):
        subjects = _pick_multi_subject_entities(conditions, resolved_entities)
        if subjects:
            plan.subject_scope = "multi"
            plan.subject_candidates.extend(_entity_candidate(subject) for subject in subjects)
    elif _wants_explicit_subject(conditions):
        subject = _pick_explicit_subject_entity(conditions, resolved_entities)
        if subject is not None:
            plan.subject_scope = "explicit"
            plan.subject_candidates.append(_entity_candidate(subject))
    elif conditions.subject_hint:
        plan.subject_scope = "explicit"
        for entity in resolved_entities:
            eid = entity.get("entity_id", "")
            if conditions.subject_hint.lower() in str(eid).lower():
                plan.subject_candidates.append(_entity_candidate(entity))

    if (
        not plan.subject_candidates
        and user_id
        and not conditions.entities
        and not resolved_entities
    ):
        plan.subject_scope = "self"
        plan.subject_candidates.append(GroundedEntityCandidate(
            entity_id=f"user:{user_id}",
            entity_type="person",
            surface="self",
            score=0.6,
            source="rule",
        ))


def _should_bind_self_subject(
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
    user_id: str | None,
) -> bool:
    del resolved_entities
    if not user_id:
        return False
    frame = conditions.semantic_frame
    if frame is not None and frame.subject_scope != "none":
        return frame.subject_scope == "self" or frame.subject_mode == "self"
    return conditions.subject_hint == "self"


def _wants_explicit_subject(conditions: L2Conditions) -> bool:
    semantic_frame = conditions.semantic_frame
    return (
        conditions.subject_hint == "explicit"
        or (
            bool(conditions.entities)
            and conditions.subject_hint in (None, "explicit")
        )
        or (
            semantic_frame is not None
            and semantic_frame.subject_scope == "explicit"
        )
    )


def _wants_multi_subject(
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
) -> bool:
    del resolved_entities
    semantic_frame = conditions.semantic_frame
    if semantic_frame is None:
        return False
    return (
        semantic_frame.subject_scope == "multi"
        or semantic_frame.subject_mode == "multi"
        or semantic_frame.relation_shape == "shared_fact"
    )


def _person_entities(resolved_entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    people: list[dict[str, Any]] = []
    for entity in resolved_entities:
        entity_type = str(entity.get("entity_type") or "").lower()
        entity_id = str(entity.get("entity_id") or "").lower()
        if entity_type in {"person", "user"} or entity_id.startswith(("person:", "user:")):
            people.append(entity)
    return people


def _pick_explicit_subject_entity(
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not resolved_entities:
        return None

    semantic_frame = conditions.semantic_frame
    mentions = list(semantic_frame.subject_mentions if semantic_frame else [])
    matches = {
        str(entity["entity_id"]): entity for mention in mentions
        for entity in resolved_entities if _entity_matches_surface(entity, mention)
    }
    if semantic_frame is not None:
        return next(iter(matches.values())) if len(matches) == 1 else None
    eligible = [entity for entity in resolved_entities if entity.get("match_source") != "vector"]
    return eligible[0] if len(eligible) == 1 else None


def _pick_multi_subject_entities(
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    semantic_frame = conditions.semantic_frame
    people = _person_entities(resolved_entities)
    if semantic_frame is None or not semantic_frame.subject_mentions:
        return []

    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for mention in semantic_frame.subject_mentions:
        matched = [entity for entity in people if _entity_matches_surface(entity, mention)]
        if len({str(entity["entity_id"]) for entity in matched}) != 1:
            return []
        entity = matched[0]
        if entity["entity_id"] not in seen:
            ordered.append(entity)
            seen.add(entity["entity_id"])
    return ordered


def _entity_matches_surface(entity: dict[str, Any], surface: str) -> bool:
    if entity.get("match_source") == "vector":
        return False
    wanted = _normalize_surface(surface)
    if not wanted:
        return False

    entity_id = str(entity.get("entity_id") or "")
    _, _, entity_slug = entity_id.partition(":")
    candidates = [
        entity_id,
        entity_slug,
        str(entity.get("canonical_name") or ""),
        str(entity.get("name") or ""),
        str(entity.get("surface") or ""),
    ]
    normalized_candidates = [_normalize_surface(candidate) for candidate in candidates]
    return any(
        candidate
        and candidate == wanted
        for candidate in normalized_candidates
    )


def _normalize_surface(value: str) -> str:
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def _entity_candidate(entity: dict[str, Any]) -> GroundedEntityCandidate:
    entity_id = str(entity.get("entity_id") or "")
    return GroundedEntityCandidate(
        entity_id=entity_id,
        entity_type=str(entity.get("entity_type") or "other"),
        surface=str(entity.get("canonical_name") or entity.get("name") or entity_id),
        score=float(entity.get("confidence", 0.8)),
        source=_map_match_source(entity.get("match_source")),
    )


def _ground_predicates(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
) -> None:
    if conditions.predicates:
        _append_predicate_candidates(plan, conditions.predicates, source="alias", score=1.0)
        if plan.predicate_candidates:
            plan.predicate_family = plan.predicate_candidates[0].family

    if conditions.semantic_frame is not None and not plan.predicate_candidates:
        frame_preds = predicates_for_semantic_frame(conditions.semantic_frame)
        if frame_preds:
            _append_predicate_candidates(plan, frame_preds, source="rule", score=0.9)
            plan.predicate_family = conditions.predicate_family or plan.predicate_candidates[0].family

    if conditions.predicate_family and not plan.predicate_candidates:
        plan.predicate_family = conditions.predicate_family
        family_preds = get_family_predicates(conditions.predicate_family)
        _append_predicate_candidates(plan, family_preds, source="family", score=0.8)


def _append_predicate_candidates(
    plan: L2GroundingPlan,
    predicates: list[str],
    *,
    source: Literal["alias", "family", "vector", "llm", "rule"],
    score: float,
) -> None:
    for pred in predicates:
        spec = get_spec(pred)
        plan.predicate_candidates.append(GroundedPredicateCandidate(
            predicate=spec.canonical if spec else pred.upper(),
            family=spec.family if spec else None,
            score=score if spec else 0.5,
            source=source if spec else "rule",
        ))


def _infer_query_kind(plan: L2GroundingPlan, conditions: L2Conditions) -> str:
    semantic_frame = conditions.semantic_frame
    if semantic_frame:
        family = semantic_frame.query_family
        if family == "affinity":
            return "preference"
        if family in ("relationship", "profile"):
            return "exact_fact"
        if family == "activity":
            return "temporal_episode"
        if family == "lookup":
            return "exact_fact"

    if plan.predicate_family:
        return _FAMILY_TO_QUERY_KIND.get(plan.predicate_family, "unknown")

    if conditions.trait_families:
        return "current_state"

    return "unknown"


def _infer_answer_kind(plan: L2GroundingPlan, conditions: L2Conditions) -> str:
    semantic_frame = conditions.semantic_frame
    if semantic_frame and semantic_frame.answer_kind != "unknown":
        return semantic_frame.answer_kind

    if plan.predicate_candidates:
        for candidate in plan.predicate_candidates:
            kinds = get_answer_kinds(candidate.predicate)
            if kinds:
                return kinds[0]

    if conditions.entity_types:
        return conditions.entity_types[0]

    return "unknown"


def _ground_object_constraints(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
    resolved_targets: dict[SemanticConstraint, str],
) -> None:
    semantic_frame = conditions.semantic_frame
    if semantic_frame:
        for constraint in semantic_frame.constraints:
            is_target = constraint.target_entity_type is not None
            plan.object_constraints.append(GroundedConstraint(
                field=constraint.facet,
                operator="eq",
                value=resolved_targets.get(constraint) if is_target else constraint.raw_value,
                confidence=0.9 if is_target else 0.6,
                scope=constraint.scope,
            ))

    object_types = conditions.entity_types
    if (
        not object_types
        and semantic_frame
        and semantic_frame.query_family == "affinity"
        and semantic_frame.answer_kind != "unknown"
    ):
        from .topology_registry import ANSWER_KIND_TOPOLOGIES

        topology = ANSWER_KIND_TOPOLOGIES.get(semantic_frame.answer_kind)
        object_types = list(topology.primary_object_types) if topology else [semantic_frame.answer_kind]
    if object_types:
        for et in object_types:
            plan.object_constraints.append(GroundedConstraint(
                field="object_type",
                operator="in",
                value=et,
                confidence=0.8,
            ))

    explicit_objects = _pick_object_mention_entities(conditions, resolved_entities)
    if explicit_objects:
        for entity in explicit_objects:
            if entity.get("entity_id") not in plan.subject_entity_ids:
                plan.object_candidates.append(_entity_candidate(entity))
        return

    # Catalog membership proves identity, not the mention's role in this query.
    # Category/topic mentions must not become an exact target-id constraint.
    # Only the semantic frame's explicit object role grants that authority.


def _pick_object_mention_entities(
    conditions: L2Conditions,
    resolved_entities: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    semantic_frame = conditions.semantic_frame
    if semantic_frame is None or not semantic_frame.object_mentions:
        return []

    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for mention in semantic_frame.object_mentions:
        for entity in resolved_entities:
            entity_id = str(entity.get("entity_id") or "")
            if entity_id in seen:
                continue
            if _entity_matches_surface(entity, mention):
                ordered.append(entity)
                seen.add(entity_id)
                break
    return ordered


def _build_temporal_context(
    conditions: L2Conditions,
    time_range: Any | None,
) -> TemporalContext:
    if time_range is None:
        return TemporalContext(mode="none")

    start = getattr(time_range, "start", None)
    end = getattr(time_range, "end", None)
    as_of = getattr(time_range, "as_of", None)

    if as_of is not None:
        return TemporalContext(
            mode="as_of",
            anchor=as_of,
            confidence=1.0,
        )

    if start is not None and end is not None:
        return TemporalContext(
            mode="during",
            start=start,
            end=end,
            confidence=0.8,
        )
    if start is not None:
        return TemporalContext(
            mode="since",
            start=start,
            confidence=0.7,
        )
    if end is not None:
        return TemporalContext(
            mode="before",
            end=end,
            confidence=0.7,
        )
    return TemporalContext(mode="none")


def _compute_plan_confidence(plan: L2GroundingPlan) -> float:
    scores: list[float] = []
    if plan.subject_candidates:
        scores.append(max(c.score for c in plan.subject_candidates))
    if plan.predicate_candidates:
        scores.append(max(c.score for c in plan.predicate_candidates))
    if plan.temporal_context.mode != "none":
        scores.append(plan.temporal_context.confidence)
    if not scores:
        return 0.3
    return sum(scores) / len(scores)


def _map_match_source(source: str | None) -> Literal["exact", "alias", "vector", "llm", "rule"]:
    if source == "exact":
        return "exact"
    if source == "alias":
        return "alias"
    if source == "vector":
        return "vector"
    return "rule"


__all__ = [
    "GroundedConstraint",
    "GroundedEntityCandidate",
    "GroundedPredicateCandidate",
    "L2GroundingPlan",
    "build_grounding_plan",
]
