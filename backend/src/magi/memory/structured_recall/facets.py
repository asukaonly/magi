"""Bounded reads of declared observation facets. Rebuilding is offline work."""

from __future__ import annotations

import json
from typing import Any

from ..archives.ports import ArchiveSearchRepository
from ..event_retrieval import EventSearchScope
from ..hybrid_retrieval.intent_time import event_bounds
from ..hybrid_retrieval.models import RetrievalQuery
from ..hybrid_retrieval.retained_scope import record_structured_dependencies
from ..l1.source_facets import scan_source_facets
from ..recall_events import recall_event_filter
from ..retrieval_budget import DEFAULT_BUDGET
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
    archives: ArchiveSearchRepository | None,
    trace: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None]:
    """Spend the aggregate window on distinct, authorized observations across both stores."""
    limit = 5000
    start, end = event_bounds(request.time_range)
    scope = EventSearchScope(
        user_id=request.user_id, session_id=request.session_id, source_filters=request.source_filters or None,
        event_types=None, domain_filters=request.domain_filters or None, exclude_domain=None,
        time_start=start, time_end=end, l1_retrieval_scopes=["fact_authoritative"],
    )
    accept = recall_event_filter(request, ("fact_authoritative",))
    active: dict[str, dict[str, Any]] = {}
    remaining = DEFAULT_BUDGET.max_batch_bytes

    async def consume(rows: list[dict[str, Any]]) -> bool:
        nonlocal remaining
        eligible = [row for row in rows if accept(row) and row["event_id"] not in active]
        if not eligible:
            return True
        allowed = await exclude_governed_events(
            eligible, event_id_blocklist=event_id_blocklist, is_local_llm=request.is_local_llm,
        )
        for row in allowed:
            key = row["event_id"]
            if key in active:
                continue
            size = len(json.dumps(row, ensure_ascii=False).encode())
            if len(active) >= limit or size > remaining:
                return False
            remaining -= size
            active[key] = row
        return True

    reason = await scan_source_facets(l1_store, scope=scope, names=names, aliases=aliases, consume=consume)
    candidates = list(active.values())
    archive_coverage = trace.get("archive_coverage") or {}
    if archive_coverage.get("status") == "stale":
        reason = "facet_archive_stale"
    elif archives is not None and (len(active) < limit or not reason):
        retained, archive_reason = await retained_facets(
            archives, l1_store=l1_store, request=request, names=names, aliases=aliases,
            accept=accept, start=start, end=end, available=limit - len(candidates),
            active=set(active), remaining=remaining, trace=trace,
        )
        reason = reason or archive_reason
        candidates.extend(retained)
    candidates.sort(key=lambda row: (row["timestamp"], row["event_id"]))
    if reason:
        trace["structured_recall_incomplete"] = reason
    if not candidates:
        return [], reason
    # A correction can land between the first active batch and the last archive callback.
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
