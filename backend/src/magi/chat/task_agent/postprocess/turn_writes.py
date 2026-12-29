"""Chat turn state persistence for post-processing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from magi_plugin_sdk.storage_models.chat_terminal import TERMINAL_CHAT_STATUSES

from magi.agent.runtime.contracts import FactRecord
from magi.agent.task_agents.common import ExecutionResult, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.chat.contracts import CHAT_DELIVERY_STATE_ADMITTED, ChatTurnRecord
from magi.chat.ports import ChatRepository
from magi.events.events import EventTypes

from ..session_run_decisions import supersession_terminal_status


@dataclass(frozen=True, slots=True)
class AdmittedReply:
    """Exact source command retained across presentation planning and acceptance."""

    turn: ChatTurnRecord
    attempt: int
    command: int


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

    async def load_reply_turn(
        self, context: ChatRuntimeContext, source: FactRecord, result: ExecutionResult,
    ) -> AdmittedReply | None:
        """Bind every presentation to the selected user fact before preparing assets."""
        payload = context.latest_payload
        if (
            not isinstance(payload, UserMessagePayload) or not payload.turn_id or not payload.turn_id.strip()
            or (payload.user_id, payload.session_id) != (context.user_id, context.session_id)
            or source.event_type != EventTypes.USER_MESSAGE
            or source.payload.get("turn_id") != payload.turn_id
            or source.payload.get("session_id") != payload.session_id
            or source.payload.get("user_id") != payload.user_id
            or (result.turn_id is not None and result.turn_id != payload.turn_id)
        ):
            raise ValueError("Reply does not match its admitted user turn")
        if self._chat_store is None:
            raise RuntimeError("Chat outcome acceptance requires a repository")
        attempt, command = source.delivery_attempt_no, source.runtime_command_id
        if type(attempt) is not int or attempt < 0 or type(command) is not int or command <= 0:
            return None
        target = (payload.user_id, payload.session_id, payload.turn_id)
        turn = await self._chat_store.get_turn(payload.turn_id)
        if turn is None or turn.status in TERMINAL_CHAT_STATUSES:
            return None
        if (turn.user_id, turn.session_id, turn.turn_id) != target:
            raise ValueError("Stored owner does not match the admitted user turn")
        delivery = await self._chat_store.get_user_turn_delivery(turn_id=turn.turn_id)
        if (
            delivery is None or delivery.delivery_state != CHAT_DELIVERY_STATE_ADMITTED
            or (delivery.user_id, delivery.session_id, delivery.turn_id) != target
            or delivery.delivery_attempt_no != attempt or delivery.current_command_id != command
        ):
            return None
        return AdmittedReply(turn, attempt, command)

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


__all__ = ["AdmittedReply", "ChatTurnStateWriter"]
