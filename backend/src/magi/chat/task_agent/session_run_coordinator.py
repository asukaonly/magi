"""Session-scoped execution coordination for chat task-agent turns."""

from __future__ import annotations

from typing import Protocol
from uuid import uuid4

from magi.runtime_trace.timing import now_wall_ms
from magi_plugin_sdk.conversation import ConversationEvent

from magi.control.run_control import DetachRequested, RetractRequested, RunControl
from magi.agent.runtime.contracts import FactRecord
from magi.core.logger import get_logger
from magi.agent.run_triggers import build_user_message_trigger
from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.run_contracts import AgentRun, PendingTurn, RUN_REPLACE_DISPOSITION
from magi.chat.execution_controls import ActiveTurnControls
from .fact_classifier import ClassifiedFact
from .delivery_dispatch import ChatDeliveryDispatchPort
from .record_lookup import has_turn_record_scope, narrows_active_read
from .run_store import SessionRunStore
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatRunClaim
from .run_input_queue import MergeRunInputs, RunInputQueue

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


class SessionRunCoordinator:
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

    def get_active_run(self, session_id: str) -> AgentRun | None:
        """Return the current active run for one session."""
        return self._run_store.get_active_run(session_id)

    def owns_run(self, run: AgentRun) -> bool:
        return self._run_store.owns_run(run)

    def request_cancel(
        self, run: AgentRun, *, requested_by: str, reason: str = "user_cancel",
        replacement: ChatInputAttempt | None = None,
    ) -> AgentRun | None:
        return self._run_store.request_cancel(
            run, requested_by=requested_by, reason=reason, replacement=replacement,
        )

    def complete_run_with_pending_inputs(self, run: AgentRun) -> tuple[bool, list[PendingTurn]]:
        """Complete one exact run and atomically detach unconsumed inputs."""
        return self._run_store.complete_active_run_with_pending_inputs(run)

    def register_active_run_control(self, run: AgentRun, control: RunControl) -> None:
        self._run_store.register_active_run_control(run, control)

    def get_active_run_control(self, run: AgentRun) -> RunControl | None:
        return self._run_store.get_active_run_control(run)

    def unregister_active_run_control(self, run: AgentRun, control: RunControl) -> None:
        self._run_store.unregister_active_run_control(run, control)

    def _control_owner(self, user_id: str, session_id: str) -> tuple[AgentRun, RunControl] | None:
        run = self._run_store.get_active_run(session_id)
        if run is None or run.status != "running" or run.trigger is None or run.trigger.requester != user_id:
            return None
        control = self._run_store.get_active_run_control(run)
        if control is None or control.retract_signal.is_requested():
            return None
        return run, control

    def current_session_controls(self, user_id: str, session_id: str) -> ActiveTurnControls | None:
        owner = self._control_owner(user_id, session_id)
        if owner is None:
            return None
        run, control = owner
        claim = run.claim
        if claim is None:
            return None
        signal = control.detach_signal
        if signal is None:
            return ActiveTurnControls(claim, "cancel_only")
        return ActiveTurnControls(claim, "detaching" if signal.is_requested() else "detach_ready")

    def request_detach(
        self,
        session_id: str,
        *,
        user_id: str,
        anchor_turn_id: str | None,
        requested_by: str,
        reason: str = "user_detach",
        note: str = "",
    ) -> AgentRun | None:
        """Request that the active run detach to background at the next boundary."""
        owner = self._control_owner(user_id, session_id.strip())
        if owner is None:
            return None
        active_run, control = owner
        if anchor_turn_id is not None and active_run.root_turn_id != anchor_turn_id:
            return None
        if control.detach_signal is None:
            return None
        signal = control.detach_signal
        if not signal.is_requested():
            signal.request(
                DetachRequested(
                    reason=reason,
                    requested_by=requested_by,
                    note=note,
                )
            )
        return active_run

    async def discard_pending_turn_for_message_delete(
        self,
        *,
        session_id: str,
        turn_id: str,
        run_id: str | None,
        revision: int | None,
    ) -> PendingTurn | None:
        """Detach one exact unconsumed user turn from its active root run."""

        return await self._run_store.discard_pending_turn_for_delete(
            session_id,
            turn_id=turn_id,
            run_id=run_id,
            revision=revision,
        )

    def create_run_input_queue(self, claim: ChatRunClaim, *, merge_inputs: MergeRunInputs) -> RunInputQueue:
        """Bind the input reader to the same claim accepted by the chat store."""
        return RunInputQueue(run_store=self._run_store, claim=claim, merge_inputs=merge_inputs)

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

    def route(self, fact: ClassifiedFact) -> AgentRun | None:
        """Only a user command may own a foreground execution."""
        if isinstance(fact.payload, UserMessagePayload):
            return self.handle_user_turn(fact.payload, source_fact=fact.source_fact)
        return None

    def handle_user_turn(
        self, payload: UserMessagePayload, *, source_fact: FactRecord | None = None,
    ) -> AgentRun:
        """Start a root only after admission has resolved any active execution."""
        active = self._run_store.get_active_run(payload.session_id)
        if active is not None and active.status != "cancelled":
            raise ValueError("A second root requires durable cancellation or completion of the active run")
        turn_id = payload.turn_id
        if not turn_id or not turn_id.strip():
            raise ValueError("A chat run requires its original user turn identity")
        owner = source_fact.chat_input_owner() if source_fact is not None else None
        if owner is not None and (owner.session_id, owner.user_id) != (payload.session_id, payload.user_id):
            raise ValueError("Admitted command does not match the active run owner")
        return self._run_store.create_active_run(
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
                fixed_reasoning=payload.fixed_reasoning is not None,
            ),
        )

    def queue_admitted_message(self, payload: UserMessagePayload, attempt: ChatInputAttempt) -> None:
        """Retain only delivery identity. The transcript owns the model input."""
        active = self._run_store.get_active_run(payload.session_id)
        if (
            active is None or not active.trigger or active.trigger.requester != payload.user_id
            or attempt.turn_id != payload.turn_id or replacement_reason(payload, active)
        ):
            raise ValueError("Message does not belong to the active run")
        self._run_store.append_pending_turn(payload.session_id, attempt)
