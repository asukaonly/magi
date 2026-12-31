"""Render L3 insights only from complete host-owned fact descriptions.

L2 producers resolve references and determine description completeness before
constructing reconcile outcomes. This consumer never turns storage values or
trait codes into substitute facts and never calls a wording model.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Literal

from ..l2.assertion_family_policy import ASSERTION_FAMILY_ALLOWLIST
from ..l2.models import ReconciledTraitOutcome

logger = logging.getLogger(__name__)

InsightKind = Literal["state_change", "trend_shift", "conflict_resolution"]

_RAW_SIGNAL = re.compile(r"\b[a-z][a-z0-9_]*_[a-z0-9_]+\s+signal\b", re.IGNORECASE)
_TRAIT_NAMESPACES = {family.removesuffix("_profile") for family in ASSERTION_FAMILY_ALLOWLIST}
_DOTTED_NAME = re.compile(r"(?<![a-zA-Z0-9])([a-z][a-z_]*)\.([a-z][a-z_]+)(?![a-zA-Z0-9])")


def is_insight_text(text: str, trait_names: Iterable[str]) -> bool:
    """Reject internal identifiers without guessing file extensions or rewriting facts."""
    if not text.strip() or _RAW_SIGNAL.search(text):
        return False
    if any(name in text for name in trait_names if "." in name or "_" in name):
        return False
    return not any(
        namespace in _TRAIT_NAMESPACES and "_" in field
        for namespace, field in _DOTTED_NAME.findall(text)
    )


def render_insight_content(
    *,
    insight_kind: InsightKind,
    outcomes: list[ReconciledTraitOutcome],
    user_lang_zh: bool,
) -> str | None:
    """Join complete facts; callers skip candidates with incomplete wording."""
    if not outcomes:
        return None
    summaries: list[str] = []
    for outcome in outcomes:
        summary = outcome.natural_summary.strip().rstrip("。.")
        if outcome.fact_completeness != "complete" or not is_insight_text(summary, [outcome.trait_name]):
            logger.info(
                "L3 insight rendering skipped because a fact description is incomplete",
                extra={"insight_kind": insight_kind, "fact_completeness": outcome.fact_completeness},
            )
            return None
        if summary not in summaries:
            summaries.append(summary)
    joined = ("；" if user_lang_zh else "; ").join(summaries[:3])
    return f"{joined}。" if user_lang_zh else f"{joined}."


__all__ = ["render_insight_content", "InsightKind", "is_insight_text"]
