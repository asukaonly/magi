"""SQLite counts, source summaries and bounded retention scans."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import aiosqlite
from .connection import event_connection
from ...event_contracts import RetentionClass
from .event_filters import L1EventFilterMixin

FACT_EVENTS_TABLE = "fact_events"


class SqliteEventMaintenanceQueries:
    _db_path: str

    async def summarize_event_sources(
        self,
        *,
        source_filters: Optional[List[str]] = None,
        cognition_eligible: Optional[bool] = None,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        exclude_memory_domain: Optional[str] = None,
        exclude_retention_class: Optional[str] = None,
        group_gap_seconds: int | None = None,
    ) -> List[Dict[str, Any]]:
        """Return lightweight source counts for a filtered L1 event window."""
        where_clause, args = L1EventFilterMixin._build_event_filters(
            source_filters=source_filters,
            cognition_eligible=cognition_eligible,
            start_time=start_time,
            end_time=end_time,
            exclude_memory_domain=exclude_memory_domain,
            exclude_retention_class=exclude_retention_class,
        )
        source_rows = f"""
            SELECT source, timestamp, importance_score FROM {FACT_EVENTS_TABLE}
            WHERE {where_clause}
        """
        grouping = "source"
        if group_gap_seconds is not None:
            if group_gap_seconds <= 0 or start_time is None or end_time is None:
                raise ValueError("Source intervals require a positive gap and bounded times")
            # RANGE gives all peers at a tied timestamp the same interval ID.
            source_rows = f"""
                WITH gaps AS (
                    SELECT *, timestamp - LAG(timestamp) OVER (
                        PARTITION BY source ORDER BY timestamp
                    ) AS gap FROM ({source_rows})
                )
                SELECT *, SUM(CASE WHEN gap > ? THEN 1 ELSE 0 END) OVER (
                    PARTITION BY source ORDER BY timestamp
                    RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                ) AS span_id FROM gaps
            """
            args.append(group_gap_seconds)
            grouping = "source, span_id"
        sql = f"""
            SELECT source, COUNT(*) AS event_count, AVG(importance_score) AS avg_importance,
                MIN(timestamp) AS min_timestamp, MAX(timestamp) AS max_timestamp
            FROM ({source_rows})
            GROUP BY {grouping}
            ORDER BY event_count DESC, source ASC, min_timestamp ASC
        """
        async with event_connection(self._db_path, profile="hot_write") as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(sql, tuple(args)) as cursor:
                rows = await cursor.fetchall()
        return [
            {
                "source": str(row["source"] or ""),
                "event_count": int(row["event_count"] or 0),
                "avg_importance": float(row["avg_importance"] or 0.0),
                "min_timestamp": (
                    float(row["min_timestamp"]) if row["min_timestamp"] is not None else None
                ),
                "max_timestamp": (
                    float(row["max_timestamp"]) if row["max_timestamp"] is not None else None
                ),
            }
            for row in rows
            if str(row["source"] or "").strip()
        ]


    async def count_events(
        self,
        *,
        session_id: Optional[str] = None,
        user_id: Optional[str] = None,
        event_id: Optional[str] = None,
        event_type: Optional[str] = None,
        exclude_event_types: Optional[List[str]] = None,
        query: Optional[str] = None,
        source_filters: Optional[List[str]] = None,
        source_item_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        l1_retrieval_scopes: Optional[List[str]] = None,
    ) -> int:
        """Count events, optionally filtered."""
        where_clause, args = L1EventFilterMixin._build_event_filters(
            session_id=session_id,
            user_id=user_id,
            event_id=event_id,
            event_type=event_type,
            exclude_event_types=exclude_event_types,
            query=query,
            source_filters=source_filters,
            source_item_id=source_item_id,
            idempotency_key=idempotency_key,
            start_time=start_time,
            end_time=end_time,
            l1_retrieval_scopes=l1_retrieval_scopes,
        )
        sql = f"SELECT COUNT(*) FROM {FACT_EVENTS_TABLE} WHERE {where_clause}"
        async with event_connection(self._db_path, profile="hot_write") as db:
            async with db.execute(sql, tuple(args)) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row else 0


    async def list_compressible_event_page(
        self,
        *,
        older_than: float,
        limit: int = 1000,
        after: tuple[float, str] | None = None,
    ) -> list[tuple[float, str]]:
        """Read one stable keyset page of active compressible retention candidates."""
        after_clause = "AND (timestamp, event_id) > (?, ?)" if after is not None else ""
        args: list[Any] = [int(RetentionClass.COMPRESSIBLE), float(older_than)]
        if after is not None:
            args.extend(after)
        args.append(int(limit))
        async with event_connection(self._db_path, profile="hot_write") as db:
            async with db.execute(
                f"""
                SELECT timestamp, event_id
                FROM {FACT_EVENTS_TABLE}
                WHERE deleted_at IS NULL
                  AND retention_class = ?
                  AND timestamp < ?
                  {after_clause}
                ORDER BY timestamp ASC, event_id ASC
                LIMIT ?
                """,
                tuple(args),
            ) as cursor:
                rows = await cursor.fetchall()
        return [(float(row[0]), str(row[1])) for row in rows]
