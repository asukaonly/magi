"""Read declared facets on retained originals with the archive's governance fence."""

from __future__ import annotations

import json
from typing import Any

from ..archives.models import ArchivedL1Evidence, ArchiveEventFilter
from ..archives.ports import ArchiveSearchRepository
from ..archives.progress import ArchiveScan, ArchiveScanTimeout, fingerprint
from ..hybrid_retrieval.models import RetrievalQuery
from ..l1.source_facets import extract_source_facets


async def retained_facets(
    archives: ArchiveSearchRepository,
    *,
    l1_store: Any,
    request: RetrievalQuery,
    names: list[str],
    aliases: set[str],
    accept: ArchiveEventFilter,
    start: float | None,
    end: float | None,
    available: int,
    remaining: int,
    active: set[str],
    trace: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None]:
    """Collect only approved rows and discard the entire buffer on read failure."""
    matched: list[dict[str, Any]] = []
    observed = 0

    def include(event: dict[str, Any]) -> bool:
        if event.get("event_id") in active or not accept(event):
            return False
        return any(
            facet.facet_name in names and facet.normalized_text_value in aliases
            for facet in extract_source_facets(event)
        )

    def collect(item: ArchivedL1Evidence) -> None:
        nonlocal remaining, observed
        observed += 1
        if len(matched) >= available or remaining <= 0:
            return
        event = {**item.event, "archived": True}
        remaining -= len(json.dumps(event, ensure_ascii=False).encode("utf-8"))
        if remaining >= 0:
            matched.append(event)

    scan = ArchiveScan(
        scope=fingerprint("structured", request.user_id, request.source_filters, names, sorted(aliases), start, end),
        bounded=start is None and end is None, observe_l1=collect, deadline=request.fallback_deadline,
    )
    reason = None
    try:
        scan.active_states = l1_store.get_raw_event_active_states
        result = await archives.search(
            layer="l1", start_time=start, end_time=end, limit=1, scan=scan,
            source_filters=tuple(request.source_filters) if request.source_filters else None,
            accept_l1=include,
        )
        if result.partial or result.total != observed:
            reason = "facet_archive_incomplete"
        elif len(matched) != observed:
            reason = "facet_window_limit"
    except ArchiveScanTimeout:
        matched.clear()
        reason = "facet_archive_incomplete"
    except Exception:
        # The clear epoch or archive revision may have changed after the last
        # callback. Do not publish anything accumulated during a failed read.
        matched.clear()
        reason = "facet_archive_failed"
    trace["structured_archive_coverage"] = {
        "status": "partial" if reason else "complete",
        "reason": reason, "scanned_rows": scan.scanned_rows,
        "scanned_files": scan.scanned_files, "budget_exhausted": scan.budget_exhausted,
    }
    return matched, reason
