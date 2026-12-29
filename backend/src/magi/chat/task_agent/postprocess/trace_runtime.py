"""Project chat admissions and accepted outcomes onto one turn lifetime."""

from __future__ import annotations

import json
from typing import Any

from magi.agent.task_agents.common import CapabilitySelection, UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext, TurnAdmissionDecision
from magi.runtime_trace.timing import now_wall_ms
from magi.chat.contracts import ChatTurnRecord
from magi.chat.ports import ChatRepository
from magi.core.logger import get_logger
from magi.runtime_trace.ids import build_root_span_id, build_trace_id, turn_span_id
from magi.runtime_trace.span_publisher import publish_trace_span, resolve_event_bus
from magi.runtime_trace.store import RuntimeTraceStore

from .delivery import PreparedChatReply

logger = get_logger(__name__)


class ChatPostprocessRuntimeTraceMixin:
    """Only admission opens a trace. Every accepted surface ends its turn."""

    _chat_store: ChatRepository | None
    _runtime_trace_store: RuntimeTraceStore | None
    _event_bus: Any

    async def record_capability_resolution(
        self,
        context: ChatRuntimeContext,
        admission: TurnAdmissionDecision,
        capabilities: CapabilitySelection,
    ) -> None:
        source, run = context.latest_payload, context.active_run
        if (
            self._runtime_trace_store is None or run is None
            or not isinstance(source, UserMessagePayload) or not source.turn_id
        ):
            return
        now = now_wall_ms()
        turn_id = source.turn_id
        await self.emit_turn_trace(
            turn_id=turn_id, session_id=context.session_id, user_id=context.user_id,
            started_at_ms=now, ended_at_ms=None, status="running", mode="agent_run",
            user_message=context.latest_user_message, run_id=run.run_id, run_revision=run.revision,
        )
        resolution = admission.capability_resolution
        payload = (
            resolution.to_event_payload() if resolution is not None
            else {"initial_exposed_tools": list(capabilities.tools)}
        )
        await publish_trace_span(
            event_bus=resolve_event_bus(fallback=self._event_bus),
            node_type="capability_resolution", name="Capability resolution",
            span_id=turn_span_id(turn_id, "capability_resolution"),
            trace_id=build_trace_id(turn_id), parent_span_id=build_root_span_id(turn_id),
            status="completed", started_at_ms=now, ended_at_ms=now, turn_id=turn_id,
            result_preview=", ".join(payload.get("initial_exposed_tools", []))[:240] or None,
            attributes={
                "admission": "agent_run",
                "input_preview": " ".join(context.latest_user_message.split())[:240] or None,
                "capability_resolution_json": json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
            },
        )

    async def emit_turn_trace(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        started_at_ms: int,
        ended_at_ms: int | None,
        status: str,
        mode: str,
        run_id: str | None,
        run_revision: int,
        user_message: str = "",
        response_preview: str | None = None,
        error_summary: str | None = None,
        superseded_by_turn_id: str | None = None,
        supersession_reason: str | None = None,
    ) -> None:
        """One observation owns status, scope and timing. Only committed text supplies a preview."""
        if self._runtime_trace_store is None or not turn_id:
            return
        attributes: dict[str, Any] = {
            "user_id": user_id, "session_id": session_id, "mode": mode,
            "run_id": run_id, "run_revision": run_revision,
            "user_message_preview": user_message[:240] or None, "error_summary": error_summary,
            "superseded_by_turn_id": superseded_by_turn_id, "supersession_reason": supersession_reason,
        }
        if self._chat_store is not None and not superseded_by_turn_id:
            try:
                previous = await self._chat_store.get_latest_superseded_turn(anchor_turn_id=turn_id)
                if previous is not None and (previous.user_id, previous.session_id) == (user_id, session_id):
                    attributes["continued_from_turn_id"] = previous.turn_id
                    attributes["continued_from_trace_id"] = previous.trace_id or build_trace_id(previous.turn_id)
            except Exception:
                logger.warning("Unable to read trace continuation", turn_id=turn_id, exc_info=True)
        await publish_trace_span(
            event_bus=resolve_event_bus(fallback=self._event_bus),
            node_type="turn", name="Chat turn", span_id=build_root_span_id(turn_id),
            trace_id=build_trace_id(turn_id), turn_id=turn_id, status=status,
            started_at_ms=started_at_ms, ended_at_ms=ended_at_ms if ended_at_ms is not None else started_at_ms,
            result_preview=response_preview, attributes=attributes,
        )

    async def _trace_closed_turn(self, turn: ChatTurnRecord) -> None:
        """Project a durable outcome that owns no new assistant response."""
        try:
            await self.emit_turn_trace(
                turn_id=turn.turn_id, session_id=turn.session_id, user_id=turn.user_id,
                started_at_ms=turn.created_at_ms, ended_at_ms=turn.completed_at_ms,
                status=turn.status, mode=turn.execution_mode or "agent_run",
                run_id=turn.run_id, run_revision=turn.run_revision, error_summary=turn.error_text,
                superseded_by_turn_id=turn.superseded_by_turn_id, supersession_reason=turn.supersession_reason,
            )
        except Exception:
            logger.warning("Unable to project committed turn", turn_id=turn.turn_id, exc_info=True)

    async def _trace_accepted_reply(self, context: ChatRuntimeContext, reply: PreparedChatReply) -> None:
        if self._runtime_trace_store is None:
            return
        turn = reply.admission.turn
        preview = (reply.response_text[:240] or None) if reply.has_message else None
        await self.emit_turn_trace(
            turn_id=turn.turn_id, session_id=turn.session_id, user_id=turn.user_id,
            started_at_ms=reply.started_at_ms, ended_at_ms=reply.now_ms,
            status=reply.terminal_status, mode=reply.execution_mode, run_id=reply.admission.claim.run_id,
            run_revision=reply.admission.claim.revision, user_message=context.latest_user_message,
            response_preview=preview, error_summary=reply.terminal_error,
        )
        if not reply.has_message:
            return
        bus = resolve_event_bus(fallback=self._event_bus)
        trace_id = build_trace_id(turn.turn_id)
        parent = build_root_span_id(turn.turn_id)
        plan = reply.response_plan
        if plan is not None and plan.segments and reply.terminal_status == "completed":
            previews = [" ".join(segment.content.split())[:72] for segment in plan.segments]
            output = f"{len(plan.segments)} message segments"
            if any(previews):
                output += f": {' | '.join(part for part in previews if part)[:180]}"
            await publish_trace_span(
                event_bus=bus, node_type="rhythm_processing", name="Response rhythm processing",
                span_id=turn_span_id(turn.turn_id, "rhythm_processing"),
                trace_id=trace_id, parent_span_id=parent, turn_id=turn.turn_id,
                status="completed", started_at_ms=reply.rhythm_started_at_ms, ended_at_ms=reply.rhythm_ended_at_ms,
                result_preview=output, attributes={
                    "input_preview": " ".join(reply.response_text.split())[:240] or None,
                    "output_preview": output,
                },
            )
        await publish_trace_span(
            event_bus=bus, node_type="response_emit", name="Response emission",
            span_id=turn_span_id(turn.turn_id, "response_emit"),
            trace_id=trace_id, parent_span_id=parent, turn_id=turn.turn_id,
            status="completed", started_at_ms=reply.now_ms, ended_at_ms=reply.now_ms, result_preview=preview,
        )
