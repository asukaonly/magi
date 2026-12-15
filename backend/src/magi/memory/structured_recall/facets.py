"""Bounded reads of declared observation facets. Rebuilding is offline work."""

from __future__ import annotations

from math import isfinite
from typing import Any

from ..hybrid_retrieval.models import RetrievalQuery
from .governance import EventIdBlocklist, exclude_governed_events


def scoped_seeds(
    events: list[dict[str, Any]], request: RetrievalQuery,
) -> list[dict[str, Any]]:
    """A source restriction applies to the seed as well as to expanded matches."""
    selected = set(request.source_filters or [])
    return [
        row for row in events
        if (not selected or row.get("source") in selected)
        and (not request.user_id or row.get("user_id") in (None, request.user_id))
    ]


async def read_facets(
    l1_store: Any,
    *,
    request: RetrievalQuery,
    names: list[str],
    aliases: set[str],
    event_id_blocklist: EventIdBlocklist | None,
    multiplier: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Read one extra candidate so an incomplete window cannot claim totals."""
    limit = min(5000, max(1000, int(request.limit or 10) * multiplier))
    bounds = request.time_range or {}
    rows = await l1_store.find_events_by_source_facets(
        sources=list(request.source_filters) if request.source_filters else None,
        facet_names=names,
        normalized_text_values=sorted(aliases),
        user_id=request.user_id,
        time_start=_coerce_float(bounds.get("start")),
        time_end=_coerce_float(bounds.get("end")),
        limit=limit + 1,
    )
    allowed = await exclude_governed_events(
        rows[:limit], event_id_blocklist=event_id_blocklist, is_local_llm=request.is_local_llm,
    )
    return allowed, len(rows) > limit


def facet_coverage(
    items: list[dict[str, Any]],
    *,
    returned: int,
    truncated: bool,
    metric: str,
    scope: dict[str, Any],
) -> dict[str, Any]:
    """Missing numeric evidence cannot be replaced by a count of source updates."""
    missing = any(item.get(metric) is None for item in items)
    reason = "facet_window_limit" if truncated else "missing_metric" if missing else None
    return {
        "kind": "partial" if reason else "exhaustive",
        "can_claim_total": reason is None,
        "total_count": None if truncated else len(items),
        "returned_count": returned,
        "omitted_count": None if truncated else len(items) - returned,
        "scope": {"sources": sorted({item["source"] for item in items}), **scope},
        **({"reason": reason} if reason else {}),
    }


def _coerce_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    bound = float(value)
    if not isfinite(bound):
        raise ValueError("Facet time bounds must be finite")
    return bound
