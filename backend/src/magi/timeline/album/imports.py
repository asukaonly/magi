"""Build a first reading from one batch of imported, dated writing."""

from __future__ import annotations

import time
from zoneinfo import ZoneInfo

from ...memory.history_governance import governance_revision
from ...memory.history_imports.album import imported_words
from ...memory.l2.experiences.curation import unavailable
from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.period_originals import ReviewPeriod
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .candidates import Pool
from .selection import candidate


async def import_pool(
    history: PersonalHistory, job_id: str, zone: ZoneInfo, month: ReviewPeriod | None = None
) -> Pool:
    """Resolve only current authorized originals, using occurrence rather than ingestion time."""
    revision = await governance_revision(history.memory)
    path = history.memory.memory_db_path
    cutoff = time.time()
    if month:
        cutoff = min(month.end, cutoff)

    async def membership() -> tuple[list[str], bool]:
        result = await imported_words(
            path,
            job_id,
            start=month.start if month else None,
            end=cutoff,
            limit=1200,
        )
        if result is None:
            raise unavailable()
        return result

    ids, partial = await membership()
    originals = await history.originals(ids, include_archived=True)
    omitted = await OrganizationStore(path, history.user_id).omitted_previews(ids)
    items = []
    for row in originals:
        if row["source"] != "history_import" or row["event_id"] in omitted:
            continue
        if row["timestamp"] >= cutoff or (month and row["timestamp"] < month.start):
            continue
        pick = candidate(
            row,
            owner=history.user_id,
            zone=zone,
            include_chat=True,
            saved=False,
            experience_id=None,
        )
        if pick and not pick.photo_connection:
            items.append(pick)
    if (ids, partial) != await membership() or revision != await governance_revision(
        history.memory
    ):
        raise HistoryChanged
    return Pool(sorted(items, key=lambda p: (p.timestamp, p.event_id)), partial, frozenset())


async def import_months(history: PersonalHistory, job_id: str, zone: ZoneInfo) -> dict[str, object]:
    pool = await import_pool(history, job_id, zone)
    return {
        "months": sorted({p.day.isoformat()[:7] for p in pool.items}, reverse=True),
        "partial": pool.partial,
    }
