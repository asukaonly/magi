"""Runtime trace row loading helpers for chat trace reads."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Protocol, cast

from ...core.sqlite import connect_sqlite


class _TraceRuntimeRowsHost(Protocol):
    _runtime_trace_db_path: Path


class TraceRuntimeRowsMixin:
    """Load normalized runtime trace rows from SQLite."""

    def _latest_turn_id(
        self, *, user_id: str, session_id: str, before_turn_id: str | None,
    ) -> str | None:
        rows = self._query_trace_rows(
            """
            WITH starts AS (
                SELECT turn_id, started_at_ms AS instant
                FROM trace_turns WHERE user_id = ? AND session_id = ?
                UNION ALL
                SELECT turn_id, created_at_ms AS instant
                FROM agent_run_manifests AS m
                WHERE m.user_id = ? AND m.session_id = ?
                  AND EXISTS (SELECT 1 FROM agent_run_events AS e WHERE e.run_id = m.run_id)
            ), turns AS (
                SELECT turn_id, MIN(instant) AS started
                FROM starts WHERE TRIM(turn_id) <> '' GROUP BY turn_id
            )
            SELECT candidate.turn_id
            FROM turns AS candidate
            LEFT JOIN turns AS anchor ON anchor.turn_id = ?
            WHERE anchor.turn_id IS NULL
               OR (candidate.started, candidate.turn_id) < (anchor.started, anchor.turn_id)
            ORDER BY candidate.started DESC, candidate.turn_id DESC LIMIT 1
            """,
            (user_id, session_id, user_id, session_id, before_turn_id),
        )
        return str(rows[0]["turn_id"]) if rows else None

    def _load_trace_turn(self, *, user_id: str, session_id: str, turn_id: str) -> Optional[dict[str, Any]]:
        rows = self._query_trace_rows(
            """
            SELECT *
            FROM trace_turns
            WHERE user_id = ? AND session_id = ? AND turn_id = ?
            LIMIT 1
            """,
            (user_id, session_id, turn_id),
        )
        return rows[0] if rows else None

    def _load_session_turns(self, *, user_id: str, session_id: str) -> list[dict[str, Any]]:
        return self._query_trace_rows(
            """
            SELECT *
            FROM trace_turns
            WHERE user_id = ? AND session_id = ?
            ORDER BY updated_at_ms ASC
            """,
            (user_id, session_id),
        )

    def _load_trace_spans(self, *, trace_id: str) -> list[dict[str, Any]]:
        if not trace_id:
            return []
        return self._query_trace_rows(
            """
            SELECT *
            FROM trace_spans
            WHERE trace_id = ? AND node_type <> 'turn_record'
            ORDER BY started_at_ms ASC, span_id ASC
            """,
            (trace_id,),
        )

    def _load_detail_rows(self, *, table: str, trace_id: str) -> list[dict[str, Any]]:
        if not trace_id:
            return []
        return self._query_trace_rows(
            f"""
            SELECT *
            FROM {table}
            WHERE trace_id = ?
            """,
            (trace_id,),
        )

    def _query_trace_rows(self, query: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        host = cast(_TraceRuntimeRowsHost, self)
        if not host._runtime_trace_db_path.exists():
            return []
        conn = connect_sqlite(host._runtime_trace_db_path, profile="hot_write")
        cur = conn.cursor()
        cur.execute(query, params)
        rows = [dict(row) for row in cur.fetchall()]
        conn.close()
        return rows


__all__ = ["TraceRuntimeRowsMixin"]
