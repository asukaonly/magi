"""Fact-kind admission helpers for the L2 cognition store."""

from __future__ import annotations

from ....core.logger import get_logger

logger = get_logger(__name__)


_EXPLICIT_SOURCES = frozenset({"rule", "structured_hint", "source_explicit"})


def validate_fact_kind(
    fact_kind: str,
    extraction_method: str,
    confidence: float,
    evidence_class: str | None = None,
) -> str:
    """Validate fact_kind against extraction_method, downgrading on mismatch."""
    if not fact_kind:
        return ""

    if extraction_method in _EXPLICIT_SOURCES:
        return fact_kind

    if fact_kind == "public_topology":
        logger.warning(
            "fact_kind_downgraded",
            original=fact_kind,
            extraction_method=extraction_method,
            confidence=confidence,
            target="explicit_fact",
        )
        return "explicit_fact"

    if fact_kind == "stable_preference" and evidence_class != "user_self_report":
        logger.warning(
            "fact_kind_downgraded",
            original=fact_kind,
            extraction_method=extraction_method,
            target="explicit_fact",
        )
        return "explicit_fact"

    return fact_kind
