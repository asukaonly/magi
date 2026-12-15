"""Bound physical archive reads by payload volume as well as row count."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
import json
from typing import Any

import aiosqlite

from ..retrieval_budget import DEFAULT_BUDGET
from .catalogue import MAX_PAYLOAD_BYTES


@dataclass(frozen=True, slots=True)
class ArchiveTable:
    name: str
    key: str
    start: str
    end: str


TABLES = {
    "l1": ArchiveTable("archived_l1_events", "event_id", "event_timestamp", "event_timestamp"),
    "l3": ArchiveTable("archived_l3_summaries", "summary_id", "period_start", "period_end"),
}


class ArchiveRows:
    """Read headers first. Even an out-of-range revision shadows older copies."""

    def __init__(self, db: aiosqlite.Connection, table: ArchiveTable, *, prefilter: bool) -> None:
        self.db = db
        self.table = table
        self._pending: list[aiosqlite.Row] = []
        self._projection = "payload_json"
        if prefilter:
            self._projection = """CASE WHEN NOT json_valid(payload_json) THEN payload_json
                WHEN matches_recall_text(json_extract(payload_json, '$.content'),
                    CASE WHEN json_type(payload_json, '$.metadata_json.projection.source_details')='array'
                         THEN payload_json END) THEN payload_json ELSE 0 END"""

    @asynccontextmanager
    async def headers(
        self, ids: tuple[str, ...] | None, start: float | None, end: float | None, before: int | None,
    ) -> AsyncIterator[aiosqlite.Cursor]:
        scope: list[str] = []
        where: list[str] = []
        args: list[Any] = []
        if start is not None:
            scope.append(f"{self.table.end} < ?")
            args.append(start)
        if end is not None:
            scope.append(f"{self.table.start} > ?")
            args.append(end)
        if ids:
            where.append(f"{self.table.key} IN (SELECT value FROM json_each(?))")
            args.append(json.dumps(ids))
        if before is not None:
            where.append("rowid < ?")
            args.append(before)
        size = "length(CAST(payload_json AS BLOB))"
        if scope:
            size = f"CASE WHEN {' OR '.join(scope)} THEN -1 ELSE {size} END"
        sql = f"SELECT rowid AS scan_row, {self.table.key}, archived_at, {size} AS bytes FROM {self.table.name}"
        if where:
            sql += " WHERE " + " AND ".join(where)
        async with self.db.execute(sql + " ORDER BY rowid DESC", args) as cursor:
            yield cursor

    async def has_earlier(self, row: int) -> bool:
        async with self.db.execute(
            f"SELECT 1 FROM {self.table.name} WHERE rowid < ? LIMIT 1", (row,),
        ) as more:
            return await more.fetchone() is not None

    async def read(self, cursor: aiosqlite.Cursor, limit: int) -> list[dict[str, Any]]:
        if not self._pending:
            self._pending = list(await cursor.fetchmany(limit))
        rows: list[dict[str, Any]] = []
        requested: dict[int, dict[str, Any]] = {}
        volume = 0
        for header in self._pending[:limit]:
            size = header["bytes"]
            fetch = size is not None and 0 <= size <= MAX_PAYLOAD_BYTES
            if fetch and rows and volume + size > DEFAULT_BUDGET.max_batch_bytes:
                break
            row = dict(header)
            row["payload_json"] = 0 if size == -1 else None
            if fetch:
                volume += size
                requested[header["scan_row"]] = row
            rows.append(row)
        del self._pending[:len(rows)]
        if requested:
            marks = ",".join("?" for _ in requested)
            sql = (f"SELECT rowid, {self._projection} FROM {self.table.name} "
                   f"WHERE rowid IN ({marks}) ORDER BY rowid DESC")
            async with self.db.execute(sql, tuple(requested)) as data:
                for rowid, payload in await data.fetchall():
                    requested[rowid]["payload_json"] = payload
        return rows
