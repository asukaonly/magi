"""SQLite segment catalogue. The provider chooses the physical access plan."""
from __future__ import annotations

from ..ports import EventHistoryQuery
from .connection import event_connection


# Collapse a sparse catalogue only when one ordinary page replaces many reads.
_SPARSE_WINDOWS = 8
_SPARSE_ROWS = 1000


class SqliteHistorySegments:
    _db_path: str

    async def history_revisions(self) -> tuple[int, int]:
        """Return the input revision and a fence for mutation of existing facts."""
        async with event_connection(self._db_path, profile="readonly") as db:
            (row,) = await db.execute_fetchall("SELECT revision, mutations FROM l1_history_clock")
        return int(row[0]), int(row[1])

    async def history_relation_revision(self) -> int:
        """Fence original-to-original discovery without invalidating text segments."""
        async with event_connection(self._db_path, profile="readonly") as db:
            (row,) = await db.execute_fetchall("SELECT relation_revision FROM l1_history_clock")
        return int(row[0])

    async def history_segment_revisions(self, scope: EventHistoryQuery) -> list[tuple[int, int]]:
        """Return overlapping nonempty segment starts and stamps in occurrence order."""
        async with event_connection(self._db_path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT since, revision, records, (SELECT revision FROM l1_history_clock)
                    FROM l1_history_segments
                    WHERE (? IS NULL OR since+604800>?) AND (? IS NULL OR since<?)
                    ORDER BY since DESC""", (scope.start, scope.start, scope.end, scope.end),
            )
        stamps = list(rows)
        if len(stamps) >= _SPARSE_WINDOWS and sum(int(row[2]) for row in stamps) <= _SPARSE_ROWS:
            # The last removal can erase an entire week. Use the global revision,
            # in a disjoint namespace from positive per-week stamps, even on backfill.
            return [(int(stamps[-1][0]), -int(stamps[0][3]))]
        return [(int(row[0]), int(row[1])) for row in stamps]
