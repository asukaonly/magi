"""Location constraints used in retrieval query specifications."""

from __future__ import annotations

import re

from .models import SemanticConstraint

_INTERACTION_LOCATION_PATTERN = re.compile(r"在([\u4e00-\u9fffA-Za-z]{2,12})的时候喜欢去")
_TARGET_LOCATION_PATTERN = re.compile(r"在([\u4e00-\u9fffA-Za-z]{2,12})喜欢去")


def extract_location_constraint(query: str) -> SemanticConstraint | None:
    """Extract a location constraint from the query."""
    interaction_location_match = _INTERACTION_LOCATION_PATTERN.search(query)
    if interaction_location_match:
        return SemanticConstraint(
            scope="interaction",
            facet="located_in",
            raw_value=interaction_location_match.group(1),
        )

    target_location_match = _TARGET_LOCATION_PATTERN.search(query)
    if target_location_match:
        return SemanticConstraint(
            scope="target",
            facet="located_in",
            raw_value=target_location_match.group(1),
        )
    return None


def infer_semantic_constraints(query: str) -> list[SemanticConstraint]:
    """Infer structured semantic constraints from query text."""
    constraints: list[SemanticConstraint] = []
    location_constraint = extract_location_constraint(query)
    if location_constraint is not None:
        constraints.append(location_constraint)
    return constraints
