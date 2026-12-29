"""Turn row persistence for the chat store."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat import ChatTurnRecord

from magi_chat_storage.connections import ChatWriteConnections
from magi_chat_storage.relational import ChatRow
from magi_chat_storage.statements import statement

TURN_SELECT_COLUMNS = """
    turn_id, session_id, user_id, trace_id, status,
    response_mode, execution_mode, ux_plan_json, created_at_ms,
    updated_at_ms, completed_at_ms, error_text, run_id,
    run_revision, run_disposition, response_anchor_turn_id,
    superseded_by_turn_id, supersession_reason
"""


class ChatTurns:
    """Read stored turns and their supersession links."""

    def __init__(self, connections: ChatWriteConnections) -> None:
        self._connections = connections

    async def get_turn(self, turn_id: str) -> ChatTurnRecord | None:
        """Return one chat turn by ID."""
        row = await self._connections.fetchone(
            statement("""
            SELECT {part0}
            FROM chat_turns
            WHERE turn_id = ?
            """, part0=TURN_SELECT_COLUMNS),
            (turn_id,),
        )
        if row is None:
            return None
        return self.row_to_turn(row)

    async def get_latest_superseded_turn(self, *, anchor_turn_id: str) -> ChatTurnRecord | None:
        """Return the most recent turn superseded by one anchor turn."""
        row = await self._connections.fetchone(
            statement("""
            SELECT {part0}
            FROM chat_turns
            WHERE superseded_by_turn_id = ?
            ORDER BY updated_at_ms DESC, created_at_ms DESC
            LIMIT 1
            """, part0=TURN_SELECT_COLUMNS),
            (anchor_turn_id,),
        )
        if row is None:
            return None
        return self.row_to_turn(row)

    @staticmethod
    def row_to_turn(row: ChatRow) -> ChatTurnRecord:
        return ChatTurnRecord(
            turn_id=str(row["turn_id"]),
            session_id=str(row["session_id"]),
            user_id=str(row["user_id"]),
            trace_id=row["trace_id"],
            status=str(row["status"]),
            response_mode=str(row["response_mode"]),
            execution_mode=row["execution_mode"],
            ux_plan_json=str(row["ux_plan_json"]),
            created_at_ms=int(row["created_at_ms"]),
            updated_at_ms=int(row["updated_at_ms"]),
            completed_at_ms=int(row["completed_at_ms"]) if row["completed_at_ms"] is not None else None,
            error_text=row["error_text"],
            run_id=row["run_id"],
            run_revision=int(row["run_revision"] or 0),
            run_disposition=row["run_disposition"],
            response_anchor_turn_id=row["response_anchor_turn_id"],
            superseded_by_turn_id=row["superseded_by_turn_id"],
            supersession_reason=row["supersession_reason"],
        )
