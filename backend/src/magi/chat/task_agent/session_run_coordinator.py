"""Session-scoped execution coordination for chat task-agent turns."""

from __future__ import annotations

from typing import Protocol
from uuid import uuid4

from magi.agent.trace import now_wall_ms
from magi_plugin_sdk.conversation import ConversationEvent

from magi.control.run_control import RetractRequested
from magi.agent.runtime.contracts import FactRecord
from magi.core.logger import get_logger
from magi.agent.run_triggers import build_user_message_trigger
from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from .fact_classifier import ClassifiedFact
from .delivery_dispatch import ChatDeliveryDispatchPort
from .session_run_decisions import SessionFactDecision
from .session_run_lifecycle import SessionRunLifecycleMixin
from .session_turn_queue import SessionRunTurnQueueMixin
from .record_lookup import has_turn_record_scope, narrows_active_read
from .run_store import SessionRunStore
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt
from .run_input_queue import MergeRunInputs, RunInputQueue
from magi.agent.task_agents.handlers.run_contracts import RUN_REPLACE_DISPOSITION

logger = get_logger(__name__)


def replacement_reason(payload: UserMessagePayload, active: AgentRun) -> str | None:
    """Keep changes to the owner's read authority out of the old working surface."""
    if (
        not active.trigger or active.trigger.requester != payload.user_id
        or not payload.turn_id or payload.turn_id == active.root_turn_id
    ):
        return None
    if payload.run_disposition == RUN_REPLACE_DISPOSITION:
        return "user_replace"
    if narrows_active_read(payload):
        return "record_scope_changed"
    return None


class RedactionLog(Protocol):
    async def append(self, event: ConversationEvent, *, session_id: str) -> None: ...

    async def find_dependents(self, *, session_id: str, message_id: str) -> list[tuple[str, int]]: ...


class SessionRunCoordinator(SessionRunLifecycleMixin, SessionRunTurnQueueMixin):
    """Own session-scoped active run state and safe-boundary input queuing."""

    def __init__(
        self,
        *,
        run_store: SessionRunStore | None = None,
        delivery_dispatcher: ChatDeliveryDispatchPort | None = None,
        conversation_log: RedactionLog | None = None,
    ) -> None:
        self._run_store = run_store or SessionRunStore()
        self._delivery_dispatcher = delivery_dispatcher
        self._conversation_log = conversation_log

    def create_run_input_queue(
        self, *, session_id: str, user_id: str, root: ChatInputAttempt,
        run_id: str, revision: int, merge_inputs: MergeRunInputs,
    ) -> RunInputQueue:
        """Bind one safe-boundary queue to the root command and its execution."""
        return RunInputQueue(
            run_store=self._run_store, session_id=session_id, user_id=user_id, root=root,
            run_id=run_id, revision=revision, merge_inputs=merge_inputs,
        )

    def request_retract(
        self,
        *,
        session_id: str,
        payload: RetractRequested | None = None,
    ) -> bool:
        """Signal live execution before requesting external delivery retraction."""
        active_run = self._run_store.get_active_run(session_id)
        if active_run is None:
            return False
        control = self._run_store.get_active_run_control(active_run)
        if control is None:
            return False
        control.retract_signal.request(payload)

        # Also retract messages that were already delivered
        # through external channels.
        dispatcher = self._delivery_dispatcher
        if dispatcher is not None:
            import asyncio

            async def _retract_delivered_messages() -> None:
                try:
                    await dispatcher.retract_run_deliveries(
                        session_id=session_id,
                        run_id=active_run.run_id,
                    )
                except Exception:
                    logger.warning(
                        "delivery_dispatcher.retract_run_deliveries failed",
                        exc_info=True,
                    )

            # Schedule but don't block — retract on bundles is already async
            # via the cooperative signal.
            asyncio.create_task(_retract_delivered_messages())

        return True

    async def request_message_retract(
        self,
        *,
        session_id: str,
        message_id: str,
        actor: str = "system",
        payload: RetractRequested | None = None,
    ) -> bool:
        """Record the redaction, then signal its still-live consuming revision."""
        log = self._conversation_log
        if log is None:
            return False
        active = self._run_store.get_active_run(session_id)
        event = ConversationEvent(
            event_id=uuid4().hex, event_type="message_redacted", timestamp_ms=now_wall_ms(),
            actor=actor, content=None, redacts=message_id,
        )
        try:
            await log.append(event, session_id=session_id)
            dependents = await log.find_dependents(session_id=session_id, message_id=message_id)
        except Exception:
            logger.warning("Conversation redaction lookup failed", exc_info=True)
            return False
        if active is None or (active.run_id, active.revision) not in dependents:
            return False
        control = self._run_store.get_active_run_control(active)
        if control is None:
            return False
        control.retract_signal.request(payload)
        return True

    def route(self, classified_fact: ClassifiedFact) -> SessionFactDecision:
        """Only an admitted user turn may own a foreground execution."""
        if classified_fact.latest_user_payload is not None:
            return self.handle_user_turn(
                classified_fact.latest_user_payload,
                source_fact=classified_fact.latest_user_fact,
            )
        return SessionFactDecision(
            active_run=None,
            planner_fact=classified_fact.source_fact,
            planner_fact_kind=classified_fact.kind,
            planner_user_message=classified_fact.user_message,
            latest_payload=classified_fact.source_payload,
            user_id=classified_fact.user_id,
            session_id=classified_fact.session_id,
        )

    def handle_user_turn(
        self,
        payload: UserMessagePayload,
        *,
        source_fact: FactRecord | None = None,
    ) -> SessionFactDecision:
        """Start a root only after admission has resolved any active execution."""
        active_run = self._run_store.get_active_run(payload.session_id)
        turn_id = self._resolve_turn_id(payload=payload, source_fact=source_fact)
        if active_run is None or active_run.status == "cancelled":
            return self._start_root_user_turn(
                payload=payload,
                turn_id=turn_id,
                source_fact=source_fact,
            )

        raise ValueError("A second root requires durable cancellation or completion of the active run")

    def queue_admitted_message(self, payload: UserMessagePayload, attempt: ChatInputAttempt) -> None:
        """Retain only delivery identity. The transcript owns the model input."""
        active = self._run_store.get_active_run(payload.session_id)
        if (
            active is None or not active.trigger or active.trigger.requester != payload.user_id
            or attempt.turn_id != payload.turn_id or replacement_reason(payload, active)
        ):
            raise ValueError("Message does not belong to the active run")
        self._run_store.append_pending_turn(payload.session_id, attempt)

    def _start_root_user_turn(
        self,
        *,
        payload: UserMessagePayload,
        turn_id: str,
        source_fact: FactRecord | None,
    ) -> SessionFactDecision:
        owner = source_fact.chat_input_owner() if source_fact is not None else None
        if owner is not None and (owner.session_id, owner.user_id) != (payload.session_id, payload.user_id):
            raise ValueError("Admitted command does not match the active run owner")
        active_run = self._run_store.create_active_run(
            payload.session_id,
            root_turn_id=turn_id,
            root_attempt=owner.attempt if owner is not None else None,
            root_user_message=payload.content,
            trigger=build_user_message_trigger(
                source=payload.source,
                requester=payload.user_id,
                content=payload.content,
                turn_id=turn_id,
                ingress=payload.ingress,
                delivery_targets=payload.delivery_targets,
                isolated_record_scope=has_turn_record_scope(payload),
            ),
        )
        return SessionFactDecision(
            active_run=active_run,
            planner_fact=source_fact,
            planner_fact_kind=IncomingFactKind.USER_MESSAGE,
            planner_user_message=payload.content,
            latest_payload=payload,
            user_id=payload.user_id,
            session_id=payload.session_id,
            run_disposition="root",
        )
