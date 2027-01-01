"""L2 intent enrichment and semantic frame parsing."""

from __future__ import annotations

from .models import L2Conditions, L2SemanticFrame, SemanticConstraint
from .assertion_query import parse_assertion_query

_VALID_QUERY_FAMILIES = {"affinity", "relationship", "profile", "activity", "lookup"}
_VALID_SUBJECT_SCOPES = {"self", "explicit", "multi", "none"}
_VALID_RELATION_SHAPES = {
    "single_fact",
    "shared_fact",
    "between_people",
    "comparison",
    "two_hop",
    "unknown",
}
_VALID_ANSWER_KINDS = {"creator", "place", "topic", "person", "software", "media", "unknown"}
_VALID_CONSTRAINT_SCOPES = {"target", "interaction"}
_VALID_CONSTRAINT_FACETS = {"platform", "located_in", "category"}

_QUERY_FAMILY_TO_PREDICATE_FAMILY = {
    "affinity": "preference",
    "relationship": "relationship",
    "profile": "profile_fact",
    "activity": "activity",
    "lookup": "unknown",
}


def enrich_l2_conditions(conditions: L2Conditions) -> None:
    """Derive structural defaults only from an explicit semantic frame."""
    frame = conditions.semantic_frame
    if frame is None:
        return
    if conditions.relation_direction not in {"outgoing", "incoming", "both"}:
        if frame.relation_direction in {"outgoing", "incoming", "both"}:
            conditions.relation_direction = frame.relation_direction
    if not conditions.predicate_family or conditions.predicate_family == "unknown":
        conditions.predicate_family = predicate_family_from_query_family(
            frame.query_family
        )


def _validated(raw: object, valid_values: set[str], default: str) -> str:
    if isinstance(raw, str) and raw in valid_values:
        return raw
    return default


def _mentions(raw: object) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(name, str) and name.strip() for name in raw):
        raise TypeError("Expected a list of literal names")
    return [name.strip() for name in raw]


def _parse_semantic_frame(raw: dict | None) -> L2SemanticFrame | None:
    """Parse an LLM-returned semantic_frame dict into a typed dataclass."""
    if not raw or not isinstance(raw, dict):
        return None
    try:
        constraints: list[SemanticConstraint] = []
        for item in raw.get("constraints") or []:
            if not isinstance(item, dict):
                continue
            scope = item.get("scope", "")
            facet = item.get("facet", "")
            if scope not in _VALID_CONSTRAINT_SCOPES or facet not in _VALID_CONSTRAINT_FACETS:
                continue
            value = item.get("raw_value")
            constraints.append(SemanticConstraint(
                scope=scope,
                facet=facet,
                raw_value=value.strip() if isinstance(value, str) else "",
            ))
        subject_scope = _validated(raw.get("subject_scope"), _VALID_SUBJECT_SCOPES, "none")
        return L2SemanticFrame(
            query_family=_validated(raw.get("query_family"), _VALID_QUERY_FAMILIES, "lookup"),
            subject_scope=subject_scope,
            answer_kind=_validated(raw.get("answer_kind"), _VALID_ANSWER_KINDS, "unknown"),
            relation_shape=_validated(raw.get("relation_shape"), _VALID_RELATION_SHAPES, "unknown"),
            relation_direction=_validated(raw.get("relation_direction"), {"outgoing", "incoming", "both"}, "unknown"),
            subject_mentions=_mentions(raw.get("subject_mentions")),
            object_mentions=_mentions(raw.get("object_mentions")),
            constraints=constraints,
            assertion_query=parse_assertion_query(raw.get("assertion_query")),
        )
    except (TypeError, KeyError):
        return None


def predicate_family_from_query_family(query_family: str) -> str:
    return _QUERY_FAMILY_TO_PREDICATE_FAMILY.get(query_family, "unknown")
