"""Read one consistent, owner-scoped view of the chat execution journal."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
from typing import Any

from ...core.sqlite import connect_sqlite, sqlite_read_only_scope
from ..run_events import AgentRunEvent


@dataclass(frozen=True, slots=True)
class TraceRows:
    """Queries for one session inside a read-only snapshot."""

    db: sqlite3.Connection
    user_id: str
    session_id: str

    def revision(self) -> str:
        row = self.db.execute(
            "SELECT epoch, revision FROM trace_read_revisions WHERE user_id = ? AND session_id = ?",
            (self.user_id, self.session_id),
        ).fetchone()
        return f"{row[0]}:{row[1]}" if row is not None else "empty:0"

    def turn_ids(self) -> list[str]:
        rows = self.db.execute(
            """
            SELECT turn_id FROM trace_turns WHERE user_id = ? AND session_id = ?
            UNION
            SELECT turn_id FROM agent_run_manifests
            WHERE user_id = ? AND session_id = ? AND TRIM(turn_id) <> ''
            """,
            (self.user_id, self.session_id, self.user_id, self.session_id),
        )
        return [str(row[0]) for row in rows]

    def latest_turn_id(self, before_turn_id: str | None) -> str | None:
        row = self.db.execute(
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
            (self.user_id, self.session_id, self.user_id, self.session_id, before_turn_id),
        ).fetchone()
        return str(row[0]) if row is not None else None

    def turn(self, turn_id: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM trace_turns WHERE user_id = ? AND session_id = ? AND turn_id = ?",
            (self.user_id, self.session_id, turn_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def details(
        self, *, turn_id: str, trace_id: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        def query(sql: str) -> list[dict[str, Any]]:
            return [dict(row) for row in self.db.execute(sql, (trace_id, turn_id))]

        return (
            query("SELECT * FROM trace_spans WHERE trace_id = ? AND turn_id = ? ORDER BY started_at_ms, span_id"),
            query("SELECT * FROM trace_llm_calls WHERE trace_id = ? AND turn_id = ?"),
            query("SELECT * FROM trace_tools WHERE trace_id = ? AND turn_id = ?"),
        )

    def journal(
        self, *, turn_id: str, run_id: str | None,
    ) -> tuple[list[AgentRunEvent], dict[str, Any] | None]:
        """Select the bound run first, including when another manifest arrives later."""
        manifest = self.db.execute(
            """
            SELECT run_id FROM agent_run_manifests
            WHERE turn_id = ? AND session_id = ? AND user_id = ?
              AND (? IS NULL OR run_id = ?)
            ORDER BY created_at_ms DESC, run_id DESC LIMIT 1
            """,
            (turn_id, self.session_id, self.user_id, run_id, run_id),
        ).fetchone()
        if manifest is None:
            return [], None
        run_id = str(manifest[0])
        rows = self.db.execute(
            """SELECT event_id, run_id, sequence, turn_id, session_id, user_id,
                      event_type, step_index, payload_json, created_at_ms
               FROM agent_run_events WHERE run_id = ? ORDER BY sequence""",
            (run_id,),
        )
        events = [
            AgentRunEvent.from_dict({**row, "payload": json.loads(row["payload_json"])})
            for row in rows
        ]
        plan_row = self.db.execute(
            "SELECT plan_json FROM run_plans WHERE run_id = ? AND session_id = ?",
            (run_id, self.session_id),
        ).fetchone()
        plan = json.loads(plan_row[0]) if plan_row is not None else None
        return events, plan if isinstance(plan, dict) else None


@contextmanager
def read_trace_rows(path: Path, *, user_id: str, session_id: str) -> Iterator[TraceRows | None]:
    """Keep the manifest, events and all observations on the same SQLite snapshot."""
    if not path.is_file():
        yield None
        return
    with sqlite_read_only_scope(), closing(connect_sqlite(path)) as db:
        db.execute("BEGIN")
        yield TraceRows(db, user_id, session_id)
