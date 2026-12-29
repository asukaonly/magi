"""Commit the visible transcript and all of its durable delivery intents."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from magi_plugin_sdk.storage_models.chat_input import ChatInputOwner
from magi_plugin_sdk.storage_models.chat_terminal import TERMINAL_CHAT_STATUSES

from magi.agent.runtime.contracts import FactRecord
from magi.agent.task_agents.common import AssistantResponsePlan, ExecutionResult, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import AssistantSurfaceMode, ChatRuntimeContext
from magi.chat.contracts import ChatMessageRecord, ChatTurnRecord
from magi.chat.ports import ChatRepository
from magi.delivery.routing import DeliveryPlan
from magi.events.events import EventTypes
from magi.memory.post_turn_contracts import PostTurnSource
from magi.runtime_trace.ids import build_trace_id

from .message_writes import ChatAssistantMessageWriter


@dataclass(frozen=True, slots=True)
class AdmittedReply:
    """Exact source command retained across presentation planning and acceptance."""

    turn: ChatTurnRecord
    owner: ChatInputOwner

    def __post_init__(self) -> None:
        if (self.turn.session_id, self.turn.user_id, self.turn.turn_id) != (
            self.owner.session_id, self.owner.user_id, self.owner.attempt.turn_id,
        ):
            raise ValueError("Reply does not match its admitted user turn")


class ChatOutcomeWriter:
    """Build one surface and return only messages accepted by the store."""

    def __init__(self, *, chat_store: ChatRepository | None) -> None:
        self._chat_store = chat_store
        self._messages = ChatAssistantMessageWriter(chat_store=chat_store)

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
        try:
            owner = source.chat_input_owner()
        except ValueError:
            return None
        if owner is None:
            return None
        target = (payload.user_id, payload.session_id, payload.turn_id)
        turn = await self._chat_store.get_turn(payload.turn_id)
        if turn is None or turn.status in TERMINAL_CHAT_STATUSES:
            return None
        if (turn.user_id, turn.session_id, turn.turn_id) != target:
            raise ValueError("Stored owner does not match the admitted user turn")
        delivery = await self._chat_store.get_user_turn_delivery(turn_id=turn.turn_id)
        if delivery is None or not owner.is_admitted(delivery):
            return None
        return AdmittedReply(turn, owner)

    async def commit(
        self,
        *,
        admission: AdmittedReply,
        post_turn_source: PostTurnSource,
        execution_mode: str | None,
        ux_plan: dict[str, Any],
        response_text: str,
        response_plan: AssistantResponsePlan | None = None,
        attachments: list[dict[str, Any]] | None = None,
        message_payload: dict[str, Any] | None = None,
        started_at_ms: int,
        completed_at_ms: int,
        context_usage: dict[str, Any] | None = None,
        run_id: str | None = None,
        run_revision: int = 0,
        run_disposition: str | None = None,
        persona_id: str | None = None,
        terminal_status: str = "completed",
        terminal_error: str | None = None,
        delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        """Return None for rejected ownership and an empty list for a silent surface."""
        if self._chat_store is None:
            raise RuntimeError("Chat outcome acceptance requires a repository")
        turn = admission.turn
        mode = AssistantSurfaceMode(ux_plan["assistant_surface_mode"])
        messages: list[ChatMessageRecord] = []
        if mode is AssistantSurfaceMode.FINAL_ONLY:
            if response_plan is not None:
                messages = await self._messages.build_rhythm_segments(
                    turn=turn, response_plan=response_plan,
                    attachments=attachments, message_payload=message_payload,
                    completed_at_ms=completed_at_ms,
                    persona_id=persona_id,
                )
            else:
                messages = [await self._messages.build_final_message(
                    turn=turn, response_text=response_text,
                    attachments=attachments, message_payload=message_payload,
                    completed_at_ms=completed_at_ms,
                    persona_id=persona_id,
                )]
        committed: list[ChatMessageRecord] | None = await self._chat_store.commit_user_turn_assistant_outcome(
            owner=admission.owner, post_turn_source=post_turn_source, messages=messages,
            attachment_payloads_by_message_id={
                message.message_id: (attachments or None) if index == len(messages) - 1 else None
                for index, message in enumerate(messages)
            },
            trace_id=build_trace_id(turn.turn_id), execution_mode=execution_mode,
            ux_plan=ux_plan, response_mode=mode.value,
            started_at_ms=started_at_ms, completed_at_ms=completed_at_ms, context_usage=context_usage,
            run_id=run_id, run_revision=run_revision, run_disposition=run_disposition,
            terminal_status=terminal_status, terminal_error=terminal_error, delivery_plan=delivery_plan,
        )
        return committed
