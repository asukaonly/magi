"""Count reference losses without promoting the references or sending them to a model."""

from __future__ import annotations

import time

from ...memory.history_governance import governance_revision
from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .ballot import shortlist
from .candidates import build_pool
from .observations import observation
from .reading import Scope
from .selection import LIMIT, Pick, candidate, ranked


async def check_coverage(
    history: PersonalHistory, scope: Scope, references: set[str]
) -> dict[str, int | bool]:
    """Replay ordinary discovery, then compare the owner's independent reference set."""
    month = scope.period
    memory = history.memory
    async with memory.memory_operation_guard():
        revision = await governance_revision(memory)
        now = time.time()
        if not month.current(now):
            raise HistoryChanged
        # Do not inject keeps, requested IDs or search matches into the candidate pool.
        pool = await build_pool(
            history,
            month,
            now=now,
            include_chat=scope.include_chat,
            include_web=scope.include_web,
            compare_history=scope.compare_history,
        )
        originals = await history.originals(sorted(references), include_archived=True)
        in_range = {
            row["event_id"]: row
            for row in originals
            if month.start <= row["timestamp"] < min(now, month.end)
        }
        omitted = await OrganizationStore(memory.memory_db_path, history.user_id).omitted_previews(
            sorted(in_range)
        )

        def visible(item: Pick) -> bool:
            return not item.photo_connection or (item.source, item.photo_connection) in scope.photos

        eligible: set[str] = set()
        for key, row in in_range.items():
            item = candidate(
                row,
                owner=history.user_id,
                zone=month.zone,
                include_chat=scope.include_chat,
                saved=False,
                experience_id=None,
            )
            if key not in omitted and (
                (item and visible(item)) or observation(row, month.zone, web=scope.include_web)
            ):
                eligible.add(key)

        if revision != await governance_revision(memory):
            raise HistoryChanged
        local = [item for item in pool.items if visible(item)]
        allowed = [item for item in local if item.model_allowed]

        def matches(items: list[Pick]) -> int:
            return len(eligible.intersection(key for item in items for key in item.evidence))

        total = matches(local)
        return {
            "references": len(references),
            "unavailable": len(references) - len(in_range),
            "excluded": len(in_range) - len(eligible),
            "missed": len(eligible) - total,
            "preview": len(pool.sampled & eligible),
            "candidates": total,
            "selected": matches(ranked(local, limit=LIMIT)),
            "permitted": matches(allowed),
            "shortlisted": matches(shortlist(local, month.zone)),
            "partial": pool.partial,
        }
