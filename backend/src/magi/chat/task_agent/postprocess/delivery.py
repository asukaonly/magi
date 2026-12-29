"""Final response delivery helpers for chat post-processing."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol, cast

from magi_plugin_sdk.delivery import DeliveryContent

from magi.agent.task_agents.common import AssistantResponsePlan, ExecutionResult
from magi.agent.task_agents.handlers.contracts import AssistantSurfaceMode, ChatParseOutcome, ChatRuntimeContext
from magi.delivery.contracts import DeliveryFanoutResult
from magi.chat.contracts import ChatMessageRecord
from magi.delivery.routing import DeliveryPlan
from magi.core.logger import get_logger

from .message_payloads import resolve_reaction_text
from .outcome_writer import AdmittedReply

logger = get_logger(__name__)


class _DeliveryPostprocessHostProtocol(Protocol):
    _deliver_final_response: Callable[..., Awaitable[DeliveryFanoutResult]] | None
    _runtime_notifier: Any

    async def emit_execution_control_notification(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str | None,
        run_id: str | None,
        state: str,
        can_cancel: bool,
        label: str | None = None,
    ) -> None: ...


@dataclass(slots=True)
class PreparedChatReply:
    event_emitter: Any
    ux_plan: dict[str, Any]
    response_text: str
    correlation_id: str | None
    admission: AdmittedReply
    execution_mode: str
    started_at_ms: int
    response_plan: AssistantResponsePlan | None
    rhythm_started_at_ms: int
    rhythm_ended_at_ms: int
    terminal_status: str
    terminal_error: str | None
    now_ms: int = 0
    history_stored: bool = False
    memory_updated: bool = False
    trace_summary: dict[str, Any] | None = None
    committed_messages: list[ChatMessageRecord] = field(default_factory=list)
    delivery_plan: DeliveryPlan | None = None

    @property
    def trace_available(self) -> bool:
        return self.trace_summary is not None and self.trace_summary.get("trace_available") is True

    @property
    def turn_id(self) -> str:
        return self.admission.turn.turn_id

    @property
    def has_message(self) -> bool:
        return AssistantSurfaceMode(self.ux_plan["assistant_surface_mode"]) is AssistantSurfaceMode.FINAL_ONLY


class ChatPostprocessDeliveryMixin:
    """Deliver persisted chat outcomes to runtime consumers."""

    async def _deliver_chat_response_outcome(
        self,
        context: ChatRuntimeContext,
        result: ExecutionResult,
        prepared: PreparedChatReply,
    ) -> ChatParseOutcome:
        """Deliver the accepted rows or the accepted non-message presentation."""
        host = cast(_DeliveryPostprocessHostProtocol, self)
        if not prepared.has_message:
            try:
                await host._runtime_notifier.emit_turn_ux_plan(
                    user_id=context.user_id, session_id=context.session_id, turn_id=prepared.turn_id,
                    ux_plan=prepared.ux_plan, message_id=None, message_kind=None, timestamp_ms=prepared.now_ms,
                )
                if prepared.ux_plan["assistant_surface_mode"] == "reaction_only":
                    await self._deliver_agent_response(
                        context=context, turn_id=prepared.turn_id,
                        response_text=resolve_reaction_text(prepared.ux_plan),
                        attachments=[], message_payload={}, trace_summary=None, trace_available=False,
                        ux_plan=prepared.ux_plan, message_id=None,
                        message_kind="assistant_reaction", persona_id=context.active_persona_id,
                    )
            finally:
                await self._emit_response_completion(context, prepared)
            return ChatParseOutcome(False, False, False, False)

        if prepared.response_plan is not None:
            await self._emit_segmented_agent_response_notifications(
                context=context, result=result, turn_id=prepared.turn_id,
                response_plan=prepared.response_plan, messages=prepared.committed_messages,
                trace_summary=prepared.trace_summary, trace_available=prepared.trace_available,
            )
            await self._emit_response_completion(context, prepared)
        else:
            message = prepared.committed_messages[0]
            if result.streamed:
                await host._runtime_notifier.emit_chat_message_upsert(
                    user_id=context.user_id, session_id=context.session_id, message_id=message.message_id,
                )
            # Streaming clients already saw the chunks. Other destinations still
            # receive the final accepted reply after the local commit.
            await self._deliver_agent_response(
                context=context, turn_id=prepared.turn_id, response_text=message.content_text or "",
                attachments=result.attachments, message_payload=result.message_payload,
                trace_summary=prepared.trace_summary, trace_available=prepared.trace_available,
                ux_plan=prepared.ux_plan, message_id=message.message_id, message_kind=message.message_kind,
                persona_id=message.persona_id, exclude_chat_sse=result.streamed,
            )
            if result.streamed:
                await self._emit_response_completion(context, prepared)
        await prepared.event_emitter.emit_chat_response_event(
            user_id=context.user_id, session_id=context.session_id, response=prepared.response_text,
            correlation_id=prepared.correlation_id, turn_id=prepared.turn_id,
            trace_summary=prepared.trace_summary, trace_available=prepared.trace_available,
        )
        return ChatParseOutcome(True, prepared.history_stored, prepared.memory_updated, False)

    async def _emit_response_completion(
        self, context: ChatRuntimeContext, prepared: PreparedChatReply,
    ) -> None:
        host = cast(_DeliveryPostprocessHostProtocol, self)
        await host.emit_execution_control_notification(
            user_id=context.user_id, session_id=context.session_id, turn_id=prepared.turn_id,
            run_id=context.session_run_id, state=prepared.terminal_status, can_cancel=False,
        )

    async def _deliver_agent_response(
        self,
        *,
        context: ChatRuntimeContext,
        turn_id: str | None,
        response_text: str,
        attachments: list[dict[str, Any]] | None,
        message_payload: dict[str, Any] | None,
        trace_summary: dict[str, Any] | None,
        trace_available: bool,
        ux_plan: dict[str, Any] | None,
        message_id: str | None,
        message_kind: str | None,
        persona_id: str | None,
        exclude_chat_sse: bool = False,
        exclude_channel_types: frozenset[str] = frozenset(),
    ) -> DeliveryFanoutResult:
        host = cast(_DeliveryPostprocessHostProtocol, self)
        if host._deliver_final_response is None:
            return DeliveryFanoutResult()
        content = DeliveryContent(
            text=response_text,
            attachments=tuple(attachments or ()),
            turn_id=turn_id,
            message_id=message_id,
            message_kind=message_kind,
            persona_id=str(persona_id or "").strip() or None,
            trace_summary=trace_summary,
            trace_available=trace_available,
            ux_plan=ux_plan,
            message_payload=dict(message_payload or {}),
        )
        delivery_kwargs: dict[str, Any] = {"content": content}
        if exclude_chat_sse:
            delivery_kwargs["exclude_chat_sse"] = True
        if exclude_channel_types:
            delivery_kwargs["exclude_channel_types"] = tuple(
                sorted(exclude_channel_types)
            )
        return await host._deliver_final_response(context, **delivery_kwargs)

    async def _emit_segmented_agent_response_notifications(
        self,
        *,
        context: ChatRuntimeContext,
        result: ExecutionResult,
        turn_id: str | None,
        response_plan: AssistantResponsePlan,
        messages: list[ChatMessageRecord],
        trace_summary: dict[str, Any] | None,
        trace_available: bool,
    ) -> None:
        attachments = result.attachments
        total = len(messages)
        excluded_channel_types: set[str] = set()
        for index, message in enumerate(messages):
            try:
                if index > 0:
                    delay_ms = 0
                    if index < len(response_plan.segments):
                        delay_ms = int(response_plan.segments[index].delay_ms or 0)
                    if delay_ms > 0:
                        await asyncio.sleep(delay_ms / 1000.0)
                segment_payload = self._parse_message_payload(message.payload_json)
                delivery_result = await self._deliver_agent_response(
                    context=context,
                    turn_id=turn_id,
                    response_text=str(message.content_text or ""),
                    attachments=attachments if index == total - 1 else [],
                    message_payload=segment_payload,
                    trace_summary=trace_summary,
                    trace_available=trace_available,
                    ux_plan=result.ux_plan,
                    message_id=message.message_id,
                    message_kind=message.message_kind,
                    persona_id=message.persona_id,
                    exclude_channel_types=frozenset(excluded_channel_types),
                )
                failures = delivery_result.failures
                if not failures:
                    continue
                failed_types = {
                    str(failure.target.channel_type or "").strip()
                    for failure in failures
                }
                failed_types.discard("")
                excluded_channel_types.update(failed_types)
                logger.warning(
                    "Segmented response notification failed for channel targets; "
                    "later segments will skip those channels",
                    turn_id=turn_id,
                    segment_index=index,
                    failed_channel_types=sorted(failed_types),
                    successful_channels=len(delivery_result.receipts),
                )
            except Exception:
                logger.warning(
                    "Segmented response notification stopped after an unknown "
                    "delivery failure; keeping the durable segmented response",
                    turn_id=turn_id,
                    segment_index=index,
                    exc_info=True,
                )
                return

    @staticmethod
    def _parse_message_payload(raw_payload_json: str | None) -> dict[str, Any]:
        if not raw_payload_json:
            return {}
        try:
            parsed = json.loads(raw_payload_json)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}


__all__ = ["ChatPostprocessDeliveryMixin", "PreparedChatReply"]
