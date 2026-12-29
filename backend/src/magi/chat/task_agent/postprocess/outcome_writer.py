"""Commit the visible transcript and all of its durable delivery intents."""
from __future__ import annotations

from typing import Any, Callable, TypedDict

from magi.memory.post_turn_contracts import PostTurnSource

from magi.agent.task_agents.common import AssistantResponsePlan
from magi.chat import ChatMessageRecord, ChatRepository
from magi.delivery.routing import DeliveryPlan

from .message_writes import ChatAssistantMessageWriter
from .turn_writes import ChatTurnStateWriter


class _Acceptance(TypedDict):
    """Fields shared by the two ownership-checked storage transactions."""

    post_turn_source: PostTurnSource
    turn_id: str
    messages: list[ChatMessageRecord]
    attachment_payloads_by_message_id: dict[str, list[dict[str, object]] | None]
    trace_id: str | None
    execution_mode: str | None
    ux_plan: dict[str, Any]
    response_mode: str
    started_at_ms: int
    completed_at_ms: int
    context_usage: dict[str, Any] | None
    run_id: str | None
    run_revision: int
    run_disposition: str | None
    terminal_status: str
    terminal_error: str | None
    delivery_plan: DeliveryPlan | None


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
        delivery_identity: tuple[int, int] | None,
        post_turn_source: PostTurnSource,
        turn_id: str | None,
        execution_mode: str | None,
        ux_plan: dict[str, Any] | None,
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
        reply_to_message_id: str | None = None,
        persona_id: str | None = None,
        terminal_status: str = "completed",
        terminal_error: str | None = None,
        delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        """Return None for rejected ownership and an empty list for a silent surface."""
        if self._chat_store is None:
            raise RuntimeError("Chat outcome acceptance requires a repository")
        state = await self.turns.resolve_turn_completion(turn_id=turn_id, ux_plan=ux_plan)
        if state is None:
            return None
        messages: list[ChatMessageRecord] = []
        if state.response_mode not in {"reaction_only", "none"}:
            if response_plan is not None:
                messages = await self._messages.build_rhythm_segments(
                    turn=state.turn, turn_id=state.turn_id, response_plan=response_plan,
                    attachments=attachments, message_payload=message_payload,
                    completed_at_ms=completed_at_ms, reply_to_message_id=reply_to_message_id,
                    persona_id=persona_id,
                )
            else:
                messages = [await self._messages.build_final_message(
                    turn=state.turn, turn_id=state.turn_id, response_text=response_text,
                    attachments=attachments, message_payload=message_payload,
                    completed_at_ms=completed_at_ms, reply_to_message_id=reply_to_message_id,
                    persona_id=persona_id,
                )]
        acceptance: _Acceptance = {
            "post_turn_source": post_turn_source,
            "turn_id": state.turn_id,
            "messages": messages,
            "attachment_payloads_by_message_id": {
                message.message_id: (attachments or None) if index == len(messages) - 1 else None
                for index, message in enumerate(messages)
            },
            "trace_id": self._trace_id_factory(state.turn_id),
            "execution_mode": execution_mode,
            "ux_plan": state.ux_plan,
            "response_mode": state.response_mode,
            "started_at_ms": started_at_ms,
            "completed_at_ms": completed_at_ms,
            "context_usage": context_usage,
            "run_id": run_id,
            "run_revision": run_revision,
            "run_disposition": run_disposition,
            "terminal_status": terminal_status,
            "terminal_error": terminal_error,
            "delivery_plan": delivery_plan,
        }
        committed: list[ChatMessageRecord] | None
        if delivery_identity is None:
            committed = await self._chat_store.commit_unmanaged_assistant_outcome(**acceptance)
        else:
            attempt, command_id = delivery_identity
            committed = await self._chat_store.commit_user_turn_assistant_outcome(
                delivery_attempt_no=attempt, command_id=command_id, **acceptance,
            )
        if committed is not None and state.response_mode == "reaction_only":
            await self._messages.apply_reaction_label(
                turn=state.turn, turn_id=state.turn_id, ux_plan=state.ux_plan, updated_at_ms=completed_at_ms,
            )
        return committed
