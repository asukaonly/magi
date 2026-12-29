"""Post-processing and side effects for chat execution results."""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, TYPE_CHECKING

from magi.core.logger import get_logger
from magi.core.chat_expression import parse_chat_expression
from magi.core.chat_assets.mutations import run_chat_asset_mutation
from magi.chat.stickers import ChatStickerLibrary
from magi.agent.execution.failures import execution_failure_code
from magi.agent.runtime.contracts import FactRecord
from magi.agent.trace import (
    now_wall_ms,
)
from magi.chat.contracts import ChatMessageRecord, ChatTurnRecord
from magi.chat.ports import ChatRepository
from magi.memory.post_turn_contracts import PostTurnSource
from magi.delivery.contracts import DeliveryFanoutResult
from magi.delivery.routing import DeliveryPlan
from magi_plugin_sdk.storage_models.chat_terminal import PRE_SUCCESS_TERMINAL_CHAT_STATUSES
from magi.events.events import EventTypes
from magi.events.first_context import FIRST_CONTEXT_STORY_INTERACTION_KIND
from magi.runtime_trace import (
    RuntimeTraceStore,
)
from magi.agent.task_agents.common import (
    AssistantResponsePlan,
    ExecutionMode,
    ExecutionResult,
    IncomingFactKind,
)
from magi.agent.task_agents.handlers.contracts import AssistantSurfaceMode, ChatParseOutcome, ChatRuntimeContext
from .context_assembler import ChatContextAssembler
from .postprocess.outcome_writer import ChatOutcomeWriter
from .postprocess.notifications import ChatRuntimeNotifier
from .postprocess.delivery import ChatPostprocessDeliveryMixin, PreparedChatReply
from .postprocess.capability_projection import ChatPostprocessCapabilityMixin
from .postprocess.session import ChatPostprocessSessionMixin
from .postprocess.tool_events import ChatPostprocessToolEventMixin
from .postprocess.trace import ChatPostprocessTraceMixin
from .postprocess.utils import resolve_started_at_ms
from .postprocess.message_payloads import resolve_reaction_text
from .postprocess.terminal import failure_notice, response_state, terminal_reply
from .session_run_decisions import TurnSupersession

if TYPE_CHECKING:
    from magi.agent.response_rhythm import ResponseRhythmPlanner
    from magi.agent.post_turn_understanding import PostTurnUnderstandingService
    from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService

logger = get_logger(__name__)


class _MissingVisibleChatResponseError(RuntimeError):
    """Signal that an expected visible response produced no usable content."""


def _default_chat_read_service_factory() -> Any:
    from magi.chat import get_chat_read_service

    return get_chat_read_service()


class ChatPostProcessService(
    ChatPostprocessDeliveryMixin,
    ChatPostprocessTraceMixin,
    ChatPostprocessSessionMixin,
    ChatPostprocessToolEventMixin,
    ChatPostprocessCapabilityMixin,
):
    """Applies side effects for chat execution results."""

    def __init__(
        self,
        *,
        agent_id: str,
        context_assembler: ChatContextAssembler,
        get_event_emitter: Callable[[], Any],
        unified_memory=None,
        post_turn_understanding_service: PostTurnUnderstandingService | None = None,
        trace_read_service: "ChatTraceReadService | None" = None,
        runtime_trace_store: RuntimeTraceStore | None = None,
        chat_store: ChatRepository | None = None,
        chat_read_service_factory: Callable[[], Any] | None = None,
        complete_session_run: Callable[[str, str, int], Any] | None = None,
        resolve_session_run_status: Callable[[str, str, int], Any] | None = None,
        release_pending_inputs: Callable[[str, list[Any]], Any] | None = None,
        response_rhythm_planner: ResponseRhythmPlanner | None = None,
        event_bus: Any | None = None,
        deliver_final_response: Callable[..., Awaitable[DeliveryFanoutResult]] | None = None,
        plan_delivery: Callable[[ChatRuntimeContext], Awaitable[DeliveryPlan]] | None = None,
    ) -> None:
        self._wire_core_dependencies(
            agent_id=agent_id,
            context_assembler=context_assembler,
            get_event_emitter=get_event_emitter,
            unified_memory=unified_memory,
            post_turn_understanding_service=post_turn_understanding_service,
        )
        self._wire_output_components(
            trace_read_service=trace_read_service,
            runtime_trace_store=runtime_trace_store,
            chat_store=chat_store,
            chat_read_service_factory=chat_read_service_factory,
            event_bus=event_bus,
        )
        self._wire_session_runtime(
            complete_session_run=complete_session_run,
            resolve_session_run_status=resolve_session_run_status,
            release_pending_inputs=release_pending_inputs,
            response_rhythm_planner=response_rhythm_planner,
        )
        self._wire_delivery(deliver_final_response)
        self._plan_delivery = plan_delivery

    async def cancel_background_tasks(self) -> None:
        """Cancel detached post-processing created before a destructive clear."""

        await self._cancel_detached_background_tasks()
        self._pending_input_release_retry_keys.clear()

    async def shutdown_background_tasks(self) -> None:
        """Stop session-owned retries. The runtime owns durable post-turn work."""
        await self._cancel_detached_background_tasks()
        self._pending_input_release_retry_keys.clear()

    async def _cancel_detached_background_tasks(self) -> None:
        """Cancel and drain currently detached post-processing tasks."""

        tasks = [task for task in self._background_tasks if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background_tasks.clear()

    def has_pending_background_work(self) -> bool:
        """Return whether post-processing still owns the session."""

        return bool(self._pending_input_release_retry_keys)

    async def handle_pipeline_failure(
        self,
        *,
        source_fact: FactRecord,
        error: BaseException,
        stage: str,
    ) -> bool:
        """Persist a retryable failure for one exact admitted user turn."""

        if self._chat_store is None or source_fact.event_type != EventTypes.USER_MESSAGE:
            return False
        payload = source_fact.payload if isinstance(source_fact.payload, dict) else {}
        user_id = str(payload.get("user_id") or "").strip()
        session_id = str(payload.get("session_id") or "").strip()
        turn_id = str(payload.get("turn_id") or "").strip()
        if (
            not user_id
            or not session_id
            or not turn_id
            or source_fact.delivery_attempt_no is None
            or source_fact.runtime_command_id is None
        ):
            return False

        failure_message = failure_notice(execution_failure_code(error))
        result = await self._chat_store.finalize_user_turn_delivery_failure(
            turn_id=turn_id,
            delivery_attempt_no=int(source_fact.delivery_attempt_no),
            command_id=int(source_fact.runtime_command_id),
            user_message=failure_message,
            failure_stage=stage,
            error_type=type(error).__name__,
            updated_at_ms=now_wall_ms(),
        )
        if not result.applied:
            logger.info(
                "Chat pipeline failure finalization was superseded",
                turn_id=turn_id,
                delivery_attempt_no=int(source_fact.delivery_attempt_no),
                runtime_command_id=int(source_fact.runtime_command_id),
            )
            return False
        if not result.wrote_failure or not result.message_id:
            return True

        try:
            await self._runtime_notifier.emit_chat_message_upsert(
                user_id=user_id,
                session_id=session_id,
                message_id=result.message_id,
            )
        except Exception:
            logger.warning(
                "Failed to publish chat failure message upsert",
                turn_id=turn_id,
                exc_info=True,
            )
        event_emitter = self._get_event_emitter()
        if event_emitter is not None:
            try:
                await event_emitter.emit_chat_response_event(
                    user_id=user_id,
                    session_id=session_id,
                    response=failure_message,
                    correlation_id=source_fact.correlation_id,
                    turn_id=turn_id,
                    trace_summary=None,
                    trace_available=False,
                )
            except Exception:
                logger.warning(
                    "Failed to publish chat pipeline failure response",
                    turn_id=turn_id,
                    exc_info=True,
                )
        return True

    def _wire_core_dependencies(
        self,
        *,
        agent_id: str,
        context_assembler: ChatContextAssembler,
        get_event_emitter: Callable[[], Any],
        unified_memory: Any,
        post_turn_understanding_service: PostTurnUnderstandingService | None,
    ) -> None:
        self._agent_id = agent_id
        self._context_assembler = context_assembler
        self._tool_state_view = context_assembler.tool_state_view
        self._get_event_emitter = get_event_emitter
        self._unified_memory = unified_memory
        self._post_turn_understanding_service = post_turn_understanding_service

    def _wire_output_components(
        self,
        *,
        trace_read_service: "ChatTraceReadService | None",
        runtime_trace_store: RuntimeTraceStore | None,
        chat_store: ChatRepository | None,
        chat_read_service_factory: Callable[[], Any] | None,
        event_bus: Any | None,
    ) -> None:
        self._chat_store = chat_store
        self._trace_read_service = trace_read_service
        self._chat_read_service_factory = (
            chat_read_service_factory or _default_chat_read_service_factory
        )
        self._runtime_trace_store = runtime_trace_store
        self._event_bus = event_bus
        self._chat_outcome_writer = ChatOutcomeWriter(
            chat_store=chat_store,
            trace_id_factory=self._build_trace_id,
        )
        self._runtime_notifier = ChatRuntimeNotifier(
            runtime_trace_store=runtime_trace_store,
            chat_read_service_factory=self._chat_read_service_factory,
        )
        self._started_turn_traces: set[str] = set()

    def _wire_session_runtime(
        self,
        *,
        complete_session_run: Callable[[str, str, int], Any] | None,
        resolve_session_run_status: Callable[[str, str, int], Any] | None,
        release_pending_inputs: Callable[[str, list[Any]], Any] | None,
        response_rhythm_planner: ResponseRhythmPlanner | None,
    ) -> None:
        self._complete_session_run = complete_session_run
        self._resolve_session_run_status = resolve_session_run_status
        self._release_pending_inputs = release_pending_inputs
        self._response_rhythm_planner = response_rhythm_planner

    def _wire_delivery(
        self,
        deliver_final_response: Callable[..., Awaitable[DeliveryFanoutResult]] | None,
    ) -> None:
        self._deliver_final_response = deliver_final_response
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._pending_input_release_retry_keys: set[tuple[str, str, int]] = set()

    async def persist_turn_supersessions(
        self,
        *,
        superseded_turns: list[TurnSupersession],
        updated_at_ms: int,
    ) -> None:
        """Persist merged/interrupted turn states before new execution continues."""
        for superseded_turn in superseded_turns:
            await self._chat_outcome_writer.turns.persist_turn_supersession(
                turn_id=superseded_turn.turn_id,
                anchor_turn_id=superseded_turn.anchor_turn_id,
                reason=superseded_turn.reason,
                updated_at_ms=updated_at_ms,
            )
            await self._persist_trace_supersession(
                turn_id=superseded_turn.turn_id,
                anchor_turn_id=superseded_turn.anchor_turn_id,
                reason=superseded_turn.reason,
                updated_at_ms=updated_at_ms,
            )
            await self.mark_user_turn_delivery_terminal_if_persisted(
                turn_id=superseded_turn.turn_id,
                source_fact=None,
            )

    async def handle(
        self, context: ChatRuntimeContext, result: ExecutionResult
    ) -> ChatParseOutcome:
        prepared = await self._prepare_chat_postprocess(context, result)
        if isinstance(prepared, ChatParseOutcome):
            return prepared

        prepared.now_ms = now_wall_ms()
        if prepared.has_message:
            await self._prepare_chat_delivery_state(context, prepared)
        if not await self._persist_chat_response_outcome(
            context,
            result,
            prepared,
        ):
            return ChatParseOutcome(False, False, False, False)
        try:
            if prepared.has_message:
                await self._emit_committed_chat_response_observability(context, result, prepared)
        except Exception:
            logger.warning(
                "Failed to publish committed chat response trace",
                turn_id=prepared.turn_id,
                exc_info=True,
            )
        await self._finalize_session_run(context)
        return await self._deliver_chat_response_outcome(context, result, prepared)

    async def _prepare_chat_postprocess(
        self, context: ChatRuntimeContext, result: ExecutionResult,
    ) -> PreparedChatReply | ChatParseOutcome:
        source = context.planner_fact or context.latest_fact
        if (
            context.incoming_fact_kind is not IncomingFactKind.USER_MESSAGE
            or result.mode is ExecutionMode.FACT_ONLY or source is None
        ):
            return ChatParseOutcome(False, False, False, False)
        status = response_state(result)
        stopped = status in {"cancelled", "retracted"}
        if stopped or await self._session_run_status(context) in {"cancelling", "cancelled"}:
            await self._finalize_session_run(context, stopped=stopped)
            return ChatParseOutcome(False, False, False, False)

        admission = await self._chat_outcome_writer.turns.load_reply_turn(context, source, result)
        if admission is None:
            return ChatParseOutcome(False, False, False, False)
        plan = await self._resolve_surface(admission.turn, result, status)
        reply = terminal_reply(result, user_input=context.latest_user_message)
        emitter = self._get_event_emitter()
        if plan["assistant_surface_mode"] == "final_only":
            if not reply.text and not result.attachments:
                raise _MissingVisibleChatResponseError(
                    "A visible chat response was expected but no content was produced"
                )
            if emitter is None:
                raise RuntimeError("A visible chat response requires an event emitter")

        rhythm_started_at_ms = now_wall_ms()
        response_plan = (
            await self._build_response_rhythm_plan(result=result, response_text=reply.raw_text, ux_plan=plan)
            if status == "completed" and reply.text else None
        )
        response_text = reply.text
        if response_plan is not None:
            response_text = response_plan.aggregate_text.strip() or response_text
        return PreparedChatReply(
            event_emitter=emitter, ux_plan=plan, admission=admission,
            response_text=response_text, correlation_id=result.correlation_id or source.correlation_id,
            started_at_ms=resolve_started_at_ms(source), response_plan=response_plan,
            rhythm_started_at_ms=rhythm_started_at_ms, rhythm_ended_at_ms=now_wall_ms(),
            terminal_status=reply.status, terminal_error=reply.error,
        )

    @staticmethod
    async def _resolve_surface(
        turn: ChatTurnRecord, result: ExecutionResult, status: str,
    ) -> dict[str, Any]:
        """Only successful replies may replace a text response with a chat expression."""
        plan = dict(result.ux_plan or {})
        if status != "completed":
            plan["assistant_surface_mode"] = AssistantSurfaceMode.FINAL_ONLY.value
            plan.pop("reaction_emoji", None)
        else:
            expression = parse_chat_expression(result.response_text)
            if expression is not None and expression.sticker_id is not None:
                if result.attachments:
                    raise ValueError("Sticker-only replies cannot discard prepared attachments.")
                attachment, sticker = await run_chat_asset_mutation(
                    ChatStickerLibrary().prepare_attachment,
                    user_id=turn.user_id, session_id=turn.session_id,
                    turn_id=turn.turn_id, sticker_id=expression.sticker_id,
                )
                result.attachments = [attachment]
                result.message_payload = {**result.message_payload, "sticker": sticker}
                result.response_text = ""
                result.streamed = False
                plan["assistant_surface_mode"] = AssistantSurfaceMode.FINAL_ONLY.value
            elif expression is not None:
                plan["assistant_surface_mode"] = expression.mode
                if expression.emoji is not None:
                    plan["reaction_emoji"] = expression.emoji
            mode = AssistantSurfaceMode(plan.get("assistant_surface_mode", "final_only"))
            plan["assistant_surface_mode"] = mode.value
            if mode is not AssistantSurfaceMode.FINAL_ONLY:
                if result.attachments:
                    raise ValueError("Silent or reaction-only replies cannot discard prepared attachments.")
                if mode is AssistantSurfaceMode.REACTION_ONLY and not resolve_reaction_text(plan):
                    raise ValueError("A reaction requires one emoji")
                result.response_text = ""
                result.streamed = False
        result.ux_plan = plan
        return plan

    async def _emit_committed_chat_response_observability(
        self,
        context: ChatRuntimeContext,
        result: ExecutionResult,
        prepared: PreparedChatReply,
    ) -> None:
        """Publish response traces only after the durable outcome wins."""

        if isinstance(result.context_usage, dict):
            await self._emit_context_usage_notification(
                user_id=context.user_id,
                session_id=context.session_id,
                turn_id=prepared.turn_id,
                context_usage={
                    **result.context_usage,
                    "updated_at_ms": prepared.now_ms,
                },
            )
        if (
            prepared.response_plan is not None
            and prepared.terminal_status == "completed"
        ):
            await self._emit_response_rhythm_trace(
                user_id=context.user_id,
                session_id=context.session_id,
                turn_id=prepared.turn_id,
                response_text=prepared.response_text,
                response_plan=prepared.response_plan,
                started_at_ms=prepared.rhythm_started_at_ms,
                ended_at_ms=prepared.rhythm_ended_at_ms,
                mode=self._normalize_mode(result.mode),
                user_message=context.latest_user_message,
            )
        await self._emit_response_trace(
            user_id=context.user_id,
            session_id=context.session_id,
            turn_id=prepared.turn_id,
            response_text=prepared.response_text,
            started_at_ms=prepared.started_at_ms,
            ended_at_ms=prepared.now_ms,
            mode=self._normalize_mode(result.mode),
            user_message=context.latest_user_message,
            terminal_status=prepared.terminal_status,
            terminal_error=prepared.terminal_error,
        )

    async def _prepare_chat_delivery_state(
        self,
        context: ChatRuntimeContext,
        prepared: PreparedChatReply,
    ) -> None:
        prepared.trace_summary, prepared.trace_available = self._resolve_trace_summary(
            context=context,
            turn_id=prepared.turn_id,
        )
        if self._plan_delivery is not None:
            prepared.delivery_plan = context.owner_recall_delivery_plan or await self._plan_delivery(context)

    def _resolve_trace_summary(
        self,
        *,
        context: ChatRuntimeContext,
        turn_id: str | None,
    ) -> tuple[dict[str, Any] | None, bool]:
        if self._trace_read_service and turn_id:
            try:
                snapshot = self._trace_read_service.get_trace_snapshot(
                    user_id=context.user_id,
                    session_id=context.session_id,
                    turn_id=turn_id,
                )
                if isinstance(snapshot, dict):
                    summary = snapshot.get("summary")
                    return summary, bool(snapshot.get("summary", {}).get("trace_available"))
            except Exception as exc:
                logger.debug("Failed to fetch trace snapshot for AI_RESPONSE event: %s", exc)
        return None, False

    async def _persist_chat_response_outcome(
        self,
        context: ChatRuntimeContext,
        result: ExecutionResult,
        prepared: PreparedChatReply,
    ) -> bool:
        source = self._post_turn_source(context)

        async def commit() -> list[ChatMessageRecord] | None:
            return await self._chat_outcome_writer.commit(
                admission=prepared.admission,
                post_turn_source=source,
                response_text=prepared.response_text,
                response_plan=prepared.response_plan,
                attachments=list(result.attachments or []),
                message_payload=dict(result.message_payload or {}),
                started_at_ms=prepared.started_at_ms,
                completed_at_ms=prepared.now_ms,
                context_usage=result.context_usage,
                execution_mode=self._normalize_mode(result.mode),
                ux_plan=prepared.ux_plan,
                run_id=context.session_run_id,
                run_revision=context.session_run_revision,
                run_disposition=context.session_run_disposition,
                persona_id=context.active_persona_id,
                terminal_status=prepared.terminal_status,
                terminal_error=prepared.terminal_error,
                delivery_plan=prepared.delivery_plan,
            )

        try:
            committed = await commit()
        except Exception:
            if prepared.response_plan is None or self._chat_store is None:
                raise
            # A lost acknowledgement may follow a successful atomic commit.
            # Only a still-open turn may try an alternate presentation.
            turn = await self._chat_store.get_turn(prepared.turn_id)
            if turn is None or turn.status not in {"queued", "running"}:
                raise
            logger.warning("Segmented acceptance failed on an open turn", exc_info=True)
            prepared.response_plan = None
            committed = await commit()
        if committed is None:
            return False
        prepared.committed_messages = committed
        if bool(committed) != prepared.has_message:
            raise RuntimeError("Committed chat records do not match the admitted presentation")
        prepared.history_stored = bool(committed)
        if (
            self._post_turn_understanding_service is not None
            and prepared.terminal_status == "completed"
            and source == "conversation"
            and any(message.content_text for message in committed)
        ):
            self._post_turn_understanding_service.notify_committed()
            prepared.memory_updated = True
        return True

    @staticmethod
    def _post_turn_source(context: ChatRuntimeContext) -> PostTurnSource:
        kind = getattr(context.latest_payload, "interaction_kind", None)
        if kind == FIRST_CONTEXT_STORY_INTERACTION_KIND:
            return "first_context_story"
        return "conversation"

    async def _build_response_rhythm_plan(
        self,
        *,
        result: ExecutionResult,
        response_text: str,
        ux_plan: dict[str, Any],
    ) -> AssistantResponsePlan | None:
        if self._response_rhythm_planner is None:
            return None
        try:
            return await self._response_rhythm_planner.plan(
                response_text=response_text,
                streamed=result.streamed,
                ux_plan=ux_plan,
            )
        except Exception as exc:
            logger.debug("Conversation rhythm planning failed", error=str(exc))
            return None

    async def mark_user_turn_delivery_terminal_if_persisted(
        self,
        *,
        turn_id: str | None,
        source_fact: FactRecord | None,
    ) -> bool:
        """Close delivery only after the matching chat outcome is durable."""

        normalized_turn_id = str(turn_id or "").strip()
        if self._chat_store is None or not normalized_turn_id:
            return False
        turn = await self._chat_store.get_turn(normalized_turn_id)
        if turn is None:
            return False
        if turn.status not in PRE_SUCCESS_TERMINAL_CHAT_STATUSES:
            return False

        now_ms = now_wall_ms()
        fact_turn_id = ""
        if isinstance(source_fact, FactRecord) and isinstance(source_fact.payload, dict):
            fact_turn_id = str(source_fact.payload.get("turn_id") or "").strip()
        if (
            isinstance(source_fact, FactRecord)
            and fact_turn_id == normalized_turn_id
            and source_fact.delivery_attempt_no is not None
            and source_fact.runtime_command_id is not None
        ):
            changed = await self._chat_store.mark_user_turn_delivery_terminal(
                turn_id=normalized_turn_id,
                delivery_attempt_no=int(source_fact.delivery_attempt_no),
                command_id=int(source_fact.runtime_command_id),
                updated_at_ms=now_ms,
            )
            if not changed:
                current = await self._chat_store.get_user_turn_delivery(
                    turn_id=normalized_turn_id,
                )
                if (
                    current is not None
                    and current.delivery_state == "terminal"
                    and current.delivery_attempt_no
                    == int(source_fact.delivery_attempt_no)
                    and current.current_command_id
                    == int(source_fact.runtime_command_id)
                ):
                    return True
                logger.info(
                    "Exact user-turn delivery terminal transition was superseded",
                    turn_id=normalized_turn_id,
                    delivery_attempt_no=int(source_fact.delivery_attempt_no),
                    runtime_command_id=int(source_fact.runtime_command_id),
                )
            return bool(changed)

        delivery = await self._chat_store.get_user_turn_delivery(
            turn_id=normalized_turn_id,
        )
        if delivery is None or delivery.delivery_state == "terminal":
            return delivery is not None
        changed = await self._chat_store.reconcile_user_turn_terminal_surface(
            turn_id=normalized_turn_id,
            expected_attempt_no=delivery.delivery_attempt_no,
            updated_at_ms=now_ms,
        )
        if not changed:
            logger.info(
                "Recovered user-turn delivery terminal transition was superseded",
                turn_id=normalized_turn_id,
                delivery_attempt_no=delivery.delivery_attempt_no,
            )
        return bool(changed)
