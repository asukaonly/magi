"""SQLite segment catalogue. The provider chooses the physical access plan."""
from __future__ import annotations

from ..ports import EventHistoryQuery
from .connection import event_connection


class SqliteHistorySegments:
    _db_path: str

    async def history_revisions(self) -> tuple[int, int]:
        """Return the input revision and a fence for mutation of existing facts."""
        async with event_connection(self._db_path, profile="readonly") as db:
            (row,) = await db.execute_fetchall("SELECT revision, mutations FROM l1_history_clock")
        return int(row[0]), int(row[1])

    async def history_segment_revisions(self, scope: EventHistoryQuery) -> list[tuple[int, int]]:
        """Return overlapping nonempty segment starts and stamps in occurrence order."""
        async with event_connection(self._db_path, profile="readonly") as db:
            rows = await db.execute_fetchall(
                """SELECT since, revision FROM l1_history_segments
                    WHERE (? IS NULL OR since+604800>?) AND (? IS NULL OR since<?)
                    ORDER BY since DESC""", (scope.start, scope.start, scope.end, scope.end),
            )
        return [(int(start), int(revision)) for start, revision in rows]
