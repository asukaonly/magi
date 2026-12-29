"""Commit the visible transcript and all of its durable delivery intents."""
from __future__ import annotations

from typing import Any, Callable

from magi.memory.post_turn_contracts import PostTurnSource

from magi.agent.task_agents.common import AssistantResponsePlan
from magi.chat.contracts import ChatMessageRecord
from magi.chat.ports import ChatRepository
from magi.agent.task_agents.handlers.contracts import AssistantSurfaceMode
from magi.delivery.routing import DeliveryPlan

from .message_writes import ChatAssistantMessageWriter
from .turn_writes import AdmittedReply, ChatTurnStateWriter


class ChatOutcomeWriter:
    """Build one surface and return only messages accepted by the store."""

    def __init__(
        self,
        *,
        chat_store: ChatRepository | None,
        trace_id_factory: Callable[[str], str],
    ) -> None:
        self._chat_store = chat_store
        self._trace_id_factory = trace_id_factory
        self.turns = ChatTurnStateWriter(
            chat_store=chat_store, trace_id_factory=trace_id_factory,
        )
        self._messages = ChatAssistantMessageWriter(chat_store=chat_store)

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
            delivery_attempt_no=admission.attempt, command_id=admission.command,
            post_turn_source=post_turn_source, turn_id=turn.turn_id, messages=messages,
            attachment_payloads_by_message_id={
                message.message_id: (attachments or None) if index == len(messages) - 1 else None
                for index, message in enumerate(messages)
            },
            trace_id=self._trace_id_factory(turn.turn_id), execution_mode=execution_mode,
            ux_plan=ux_plan, response_mode=mode.value,
            started_at_ms=started_at_ms, completed_at_ms=completed_at_ms, context_usage=context_usage,
            run_id=run_id, run_revision=run_revision, run_disposition=run_disposition,
            terminal_status=terminal_status, terminal_error=terminal_error, delivery_plan=delivery_plan,
        )
        if committed is not None and mode is AssistantSurfaceMode.REACTION_ONLY:
            await self._messages.apply_reaction_label(
                turn=turn, ux_plan=ux_plan, updated_at_ms=completed_at_ms,
            )
        return committed
