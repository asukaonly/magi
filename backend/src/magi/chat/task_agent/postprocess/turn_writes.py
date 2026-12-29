"""Chat turn state persistence for post-processing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from magi.chat import ChatRepository, ChatTurnRecord
from ..session_run_decisions import supersession_terminal_status


@dataclass(frozen=True, slots=True)
class ChatTurnWriteResult:
    """Existing turn state plus the resolved response mode for follow-up writes."""

    turn: ChatTurnRecord
    turn_id: str
    response_mode: str
    ux_plan: dict[str, Any]


class ChatTurnStateWriter:
    """Persist durable per-turn state without writing transcript messages."""

    def __init__(
        self,
        *,
        chat_store: ChatRepository | None,
        trace_id_factory: Callable[[str], str],
    ) -> None:
        self._chat_store = chat_store
        self._trace_id_factory = trace_id_factory

    async def resolve_turn_completion(
        self,
        *,
        turn_id: str | None,
        ux_plan: dict[str, Any] | None,
    ) -> ChatTurnWriteResult | None:
        """Load the turn and response mode before committing visible output."""

        normalized_turn_id = str(turn_id or "").strip()
        if self._chat_store is None or not normalized_turn_id:
            return None
        existing_turn = await self._chat_store.get_turn(normalized_turn_id)
        if existing_turn is None:
            return None
        normalized_ux_plan = ux_plan if isinstance(ux_plan, dict) else {}
        response_mode = str(
            normalized_ux_plan.get("assistant_surface_mode")
            or existing_turn.response_mode
            or "final_only"
        )
        return ChatTurnWriteResult(
            turn=existing_turn,
            turn_id=normalized_turn_id,
            response_mode=response_mode,
            ux_plan=normalized_ux_plan,
        )

    async def persist_turn_supersession(
        self,
        *,
        turn_id: str,
        anchor_turn_id: str,
        reason: str,
        updated_at_ms: int,
    ) -> None:
        if self._chat_store is None:
            return
        existing_turn = await self._chat_store.get_turn(turn_id)
        if existing_turn is None:
            return
        status = supersession_terminal_status(reason)
        await self._chat_store.upsert_turn(
            ChatTurnRecord(
                turn_id=existing_turn.turn_id,
                session_id=existing_turn.session_id,
                user_id=existing_turn.user_id,
                trace_id=existing_turn.trace_id or self._trace_id_factory(turn_id),
                status=status,
                response_mode=existing_turn.response_mode,
                execution_mode=existing_turn.execution_mode,
                ux_plan_json=existing_turn.ux_plan_json,
                created_at_ms=existing_turn.created_at_ms,
                updated_at_ms=updated_at_ms,
                completed_at_ms=updated_at_ms,
                error_text=existing_turn.error_text,
                run_id=existing_turn.run_id,
                run_revision=existing_turn.run_revision,
                run_disposition=existing_turn.run_disposition,
                response_anchor_turn_id=anchor_turn_id,
                superseded_by_turn_id=anchor_turn_id,
                supersession_reason=status,
            )
        )


__all__ = ["ChatTurnStateWriter", "ChatTurnWriteResult"]
