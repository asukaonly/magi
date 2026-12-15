"""Bounded reads of declared observation facets. Rebuilding is offline work."""

from __future__ import annotations

from math import isfinite
from typing import Any

from ..archives.ports import ArchiveSearchRepository
from ..hybrid_retrieval.models import RetrievalQuery
from ..hybrid_retrieval.retained_scope import record_structured_dependencies
from ..recall_events import recall_event_filter
from .governance import EventIdBlocklist, exclude_governed_events
from .retained import retained_facets


def scoped_seeds(
    events: list[dict[str, Any]], request: RetrievalQuery,
) -> list[dict[str, Any]]:
    """A source restriction applies to the seed as well as to expanded matches."""
    accept = recall_event_filter(request, ("fact_authoritative",))
    return [row for row in events if accept(row) and row.get("correction_status") != "later_corrected"]


async def read_facets(
    l1_store: Any,
    *,
    request: RetrievalQuery,
    names: list[str],
    aliases: set[str],
    event_id_blocklist: EventIdBlocklist | None,
    multiplier: int,
    archives: ArchiveSearchRepository | None,
    trace: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None]:
    """Read one extra candidate so an incomplete window cannot claim totals."""
    limit = min(5000, max(1000, int(request.limit or 10) * multiplier))
    bounds = request.time_range or {}
    start, end = _coerce_float(bounds.get("start")), _coerce_float(bounds.get("end"))
    rows = await l1_store.find_events_by_source_facets(
        sources=list(request.source_filters) if request.source_filters else None,
        facet_names=names,
        normalized_text_values=sorted(aliases),
        user_id=request.user_id,
        time_start=start, time_end=end,
        limit=limit + 1,
    )
    reason = "facet_window_limit" if len(rows) > limit else None
    accept = recall_event_filter(request, ("fact_authoritative",))
    candidates = [row for row in rows[:limit] if accept(row)]
    archive_coverage = trace.get("archive_coverage") or {}
    if archive_coverage.get("status") == "stale":
        reason = "facet_archive_stale"
    if archives is not None and not reason:
        retained, reason = await retained_facets(
            archives, l1_store=l1_store, request=request, names=names, aliases=aliases,
            accept=accept, start=start, end=end, available=limit - len(candidates),
            active={row["event_id"] for row in rows}, trace=trace,
        )
        candidates.extend(retained)
        candidates.sort(key=lambda row: (row["timestamp"], row["event_id"]))
    if reason:
        trace["structured_recall_incomplete"] = reason
    allowed = await exclude_governed_events(
        candidates, event_id_blocklist=event_id_blocklist, is_local_llm=request.is_local_llm,
    )
    record_structured_dependencies(allowed)
    return allowed, reason


def facet_coverage(
    items: list[dict[str, Any]],
    *,
    returned: int,
    incomplete: str | None,
    metric: str,
    scope: dict[str, Any],
) -> dict[str, Any]:
    """Missing numeric evidence cannot be replaced by a count of source updates."""
    missing = any(item.get(metric) is None for item in items)
    reason = incomplete or ("missing_metric" if missing else None)
    return {
        "kind": "partial" if reason else "exhaustive",
        "can_claim_total": reason is None,
        "total_count": None if incomplete else len(items),
        "returned_count": returned,
        "omitted_count": None if incomplete else len(items) - returned,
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
