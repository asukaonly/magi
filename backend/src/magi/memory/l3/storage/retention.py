"""SQLite retention scans, archive reads and revision-checked retirement for L3."""

from __future__ import annotations

import json
from typing import Any, Protocol, cast

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ...embedding.ports import VectorIndex
from ..evidence.links import normalize_event_ids, row_to_summary_event_link, row_to_summary_task_link
from ..source_event_governance import active_summary_predicate
from .schema import SUMMARY_CHUNKS_TABLE
from .serialization import row_to_summary_dict


class _RetentionHost(Protocol):
    db_path: str
    _vector_index: VectorIndex | None

    async def initialize(self) -> None: ...

    def _bump_mutation_version(self) -> None: ...


class L3SummaryRetentionMixin:
    """Maintain live summaries and their archive relationships in bounded batches."""

    async def list_summaries_older_than(
        self,
        *,
        older_than: float,
        limit: int = 1000,
        after: tuple[float, str] | None = None,
    ) -> list[dict[str, Any]]:
        """List summaries whose covered time window ended before a cutoff."""
        host = cast(_RetentionHost, self)
        await host.initialize()
        after_clause = "AND (period_end, summary_id) > (?, ?)" if after is not None else ""
        args: list[Any] = [float(older_than)]
        if after is not None:
            args.extend(after)
        args.append(int(limit))
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT *
                FROM summaries
                WHERE {active_summary_predicate()} AND period_end < ?
                  {after_clause}
                ORDER BY period_end ASC, summary_id ASC
                LIMIT ?
                """,
                tuple(args),
            ) as cursor:
                rows = await cursor.fetchall()
        return [row_to_summary_dict(row) for row in rows]

    async def delete_summary(self, summary_id: str, *, expected_updated_at: float | None = None) -> bool:
        """Delete one summary together with its search/vector artifacts."""
        return bool(await self.delete_summaries({summary_id: expected_updated_at}))

    async def delete_summaries(self, expected: dict[str, float | None]) -> int:
        """Retire matching revisions and their search/vector artifacts as a batch."""
        if not expected:
            return 0
        host = cast(_RetentionHost, self)
        await host.initialize()
        async with sqlite_connection_async(host.db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            rows = await db.execute_fetchall(
                """SELECT s.summary_id FROM json_each(?) requested
                   JOIN summaries s ON s.summary_id = requested.key
                   WHERE requested.value IS NULL OR s.updated_at = requested.value""",
                (json.dumps(expected),),
            )
            if not rows:
                return 0
            ids = json.dumps([row[0] for row in rows])
            selected = "summary_id IN (SELECT value FROM json_each(?))"
            chunks = await db.execute_fetchall(
                f"SELECT chunk_id FROM {SUMMARY_CHUNKS_TABLE} WHERE {selected}", (ids,),
            )
            for table in (
                "summary_event_links", "summary_task_links", SUMMARY_CHUNKS_TABLE,
                "l3_summaries_fts", "summaries",
            ):
                await db.execute(f"DELETE FROM {table} WHERE {selected}", (ids,))
            await db.commit()

        if host._vector_index is not None:
            for (chunk_id,) in chunks:
                await host._vector_index.delete_entity(entity_id=str(chunk_id))
        host._bump_mutation_version()
        return len(rows)

    async def get_archive_links(
        self, summary_ids: list[str],
    ) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
        """Read event and task memberships from the same archive snapshot."""
        event_links: dict[str, list[dict[str, Any]]] = {}
        task_links: dict[str, list[dict[str, Any]]] = {}
        if not summary_ids:
            return event_links, task_links
        host = cast(_RetentionHost, self)
        await host.initialize()
        ids = json.dumps(summary_ids)
        async with sqlite_connection_async(host.db_path) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN")
            for table, convert, result in (
                ("summary_event_links", row_to_summary_event_link, event_links),
                ("summary_task_links", row_to_summary_task_link, task_links),
            ):
                rows = await db.execute_fetchall(
                    f"""SELECT * FROM {table} WHERE summary_id IN (SELECT value FROM json_each(?))
                        ORDER BY created_at, link_id""", (ids,),
                )
                for row in rows:
                    result.setdefault(row["summary_id"], []).append(convert(row))
        return event_links, task_links

    async def filter_linked_event_ids(self, event_ids: list[str]) -> list[str]:
        """Return the subset of event ids that are already covered by summary links."""
        host = cast(_RetentionHost, self)
        await host.initialize()
        normalized_ids = normalize_event_ids(event_ids)
        if not normalized_ids:
            return []

        covered: set[str] = set()
        async with sqlite_connection_async(host.db_path) as db:
            for start in range(0, len(normalized_ids), 500):
                batch = normalized_ids[start:start + 500]
                placeholders = ", ".join("?" for _ in batch)
                async with db.execute(
                    f"""
                    SELECT DISTINCT event_id
                    FROM summary_event_links AS links
                    JOIN summaries ON summaries.summary_id = links.summary_id
                    WHERE {active_summary_predicate("summaries")}
                      AND links.event_id IN ({placeholders})
                    """,
                    batch,
                ) as cursor:
                    covered.update(str(row[0]) for row in await cursor.fetchall())
        return [event_id for event_id in normalized_ids if event_id in covered]
