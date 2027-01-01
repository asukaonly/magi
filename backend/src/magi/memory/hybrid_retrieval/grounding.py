"""L2 query grounding: deterministic resolution of user queries into structured retrieval plans."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, List, Literal, Optional

from ..l2.predicate_catalog import (
    expand_predicates_via_catalog,
    get_family_predicates,
    get_spec,
)
from .topology_registry import ANSWER_KIND_TOPOLOGIES
from .traversal import target_side
from .models import AssertionQuery, IntentDecision, L2Conditions, SemanticConstraint, TemporalContext


def named_fact_subject(decision: IntentDecision, mode: str) -> str | None:
    """Return an explicitly named fact subject when the query asks about its properties."""
    if mode not in {"exact_fact", "current_state"}:
        return None
    for plan in decision.plans:
        if not isinstance(plan.conditions, L2Conditions):
            continue
        frame = plan.conditions.semantic_frame
        if frame is None or frame.subject_scope != "explicit":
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
    source: Literal["exact", "alias", "rule"] = "rule"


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
    literal_owner_id: str | None = None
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

    def answer_side(self, edge: dict[str, Any]) -> Literal["object", "subject"] | None:
        """The first hop follows query roles. The second follows the verified bridge."""
        if edge.get("_hop") == 2:
            return "object"
        return target_side(edge, self.subject_entity_ids, self.relation_direction)

    def edge_exclusion(self, edge: dict[str, Any]) -> str | None:
        side = self.answer_side(edge)
        if side is None:
            return "subject_scope_mismatch"
        if edge.get("_hop") == 2:
            return None
        if self.object_candidates and edge.get(f"{side}_id") not in self.object_entity_ids:
            return "object_scope_mismatch"
        types = {
            item.value for item in self.object_constraints
            if item.field == "object_type" and item.confidence >= 0.8
        }
        if types and edge.get(f"{side}_type") not in types:
            return "object_type_mismatch"
        return None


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


def build_grounding_plan(
    conditions: L2Conditions,
    *,
    resolved_entities: dict[str, GroundedEntityCandidate] | None = None,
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

    _ground_predicates(plan, conditions)
    plan.query_kind = _infer_query_kind(plan, conditions)
    if conditions.semantic_frame and conditions.semantic_frame.answer_kind != "unknown":
        plan.answer_kind = conditions.semantic_frame.answer_kind
    elif conditions.entity_types and len(conditions.entity_types) == 1:
        plan.answer_kind = conditions.entity_types[0]
    declared_direction = conditions.relation_direction
    if declared_direction not in {"outgoing", "incoming", "both"} and conditions.semantic_frame:
        declared_direction = conditions.semantic_frame.relation_direction
    plan.relation_direction = (
        declared_direction if declared_direction in {"outgoing", "incoming", "both"} else "both"
    )
    _ground_object_constraints(plan, conditions, resolved_targets or {})
    plan.fact_abstention_reason = _bind_roles(plan, conditions, resolved_entities or {}, user_id)
    plan.temporal_context = _build_temporal_context(conditions, time_range)
    plan.context_scope = dict(conditions.context_scope or {})
    plan.confidence = _compute_plan_confidence(plan)
    plan.allowed_evidence_classes = conditions.allowed_evidence_classes
    plan.evidence_focus_source = conditions.evidence_focus_source
    plan.predicate_source = conditions.predicate_source
    plan.allow_soft_edges = conditions.allow_soft_edges
    plan.hop2_target_type = conditions.hop2_target_type

    return plan


def _bind_roles(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
    resolved: dict[str, GroundedEntityCandidate],
    user_id: str | None,
) -> str | None:
    """An unavailable role must never widen the query or silently select the owner."""
    frame = conditions.semantic_frame
    if frame is None:
        if not user_id or not (plan.original_query or plan.content_query).strip():
            return "unresolved_subject"
        # Access to the owner's exact stored values confers no subject role.
        plan.literal_owner_id = f"user:{user_id}"
        return None
    if frame.subject_scope == "none":
        return "unresolved_subject"
    plan.subject_scope = frame.subject_scope
    if frame.subject_scope == "self":
        if not user_id or frame.subject_mentions:
            return "unresolved_subject"
        plan.subject_candidates = [
            GroundedEntityCandidate(f"user:{user_id}", "person", "self", 1.0, "rule")
        ]
    else:
        subjects = _resolve_mentions(frame.subject_mentions, resolved)
        if frame.subject_scope == "explicit" and len(subjects) != 1:
            return "unresolved_subject"
        if frame.subject_scope == "multi" and len(subjects) < 2:
            return "unresolved_subject"
        plan.subject_candidates = subjects
    if frame.object_mentions:
        objects = _resolve_mentions(frame.object_mentions, resolved)
        if not objects or set(plan.subject_entity_ids).intersection(obj.entity_id for obj in objects):
            return "unresolved_object"
        plan.object_candidates = objects
    if any(item.value is None for item in plan.object_constraints):
        return "unresolved_target"
    return None


def _resolve_mentions(
    mentions: list[str], resolved: dict[str, GroundedEntityCandidate],
) -> list[GroundedEntityCandidate]:
    selected: dict[str, GroundedEntityCandidate] = {}
    for name in mentions:
        candidate = resolved.get(name)
        if candidate is None:
            return []
        selected[candidate.entity_id] = candidate
    return list(selected.values())


def _ground_predicates(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
) -> None:
    if conditions.predicates:
        _append_predicate_candidates(plan, conditions.predicates, source="alias", score=1.0)
        if plan.predicate_candidates:
            plan.predicate_family = plan.predicate_candidates[0].family

    frame = conditions.semantic_frame
    if frame and frame.query_family == "affinity" and not plan.predicate_candidates:
        topology = ANSWER_KIND_TOPOLOGIES.get(frame.answer_kind)
        if topology and topology.primary_predicates:
            _append_predicate_candidates(plan, list(topology.primary_predicates), source="rule", score=0.9)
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


def _ground_object_constraints(
    plan: L2GroundingPlan,
    conditions: L2Conditions,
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


__all__ = [
    "GroundedConstraint",
    "GroundedEntityCandidate",
    "GroundedPredicateCandidate",
    "L2GroundingPlan",
    "build_grounding_plan",
]
