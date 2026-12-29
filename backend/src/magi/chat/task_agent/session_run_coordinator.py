"""Session-scoped execution coordination for chat task-agent turns."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from magi.control.run_control import RetractRequested
from magi.agent.runtime.contracts import FactRecord
from magi.core.logger import get_logger
from magi.agent.run_triggers import build_user_message_trigger
from magi.agent.task_agents.common import IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from .fact_classifier import ClassifiedFact
from magi.agent.task_agents.handlers.run_contracts import RunResultDisposition
from .delivery_dispatch import ChatDeliveryDispatchPort
from .session_run_decisions import SessionFactDecision
from .session_run_lifecycle import SessionRunLifecycleMixin
from .session_turn_queue import SessionRunTurnQueueMixin
from .record_lookup import has_turn_record_scope, narrows_active_read
from .run_store import SessionRunStore
from .run_input_queue import RunInputQueue
from .session_run_decisions import TurnSupersession
from magi.agent.task_agents.handlers.run_contracts import RUN_REPLACE_DISPOSITION

logger = get_logger(__name__)


def replacement_reason(payload: UserMessagePayload, active: AgentRun) -> str | None:
    """Keep changes to the owner's read authority out of the old working surface."""
    if payload.turn_id and payload.turn_id == active.root_turn_id:
        return None
    if payload.run_disposition == RUN_REPLACE_DISPOSITION:
        return "user_replace"
    if (active.trigger and active.trigger.requester == payload.user_id
            and narrows_active_read(payload)):
        return "record_scope_changed"
    return None


class SessionRunCoordinator(SessionRunLifecycleMixin, SessionRunTurnQueueMixin):
    """Own session-scoped active run state and safe-boundary input queuing."""

    def __init__(
        self,
        *,
        run_store: SessionRunStore | None = None,
        delivery_dispatcher: ChatDeliveryDispatchPort | None = None,
        conversation_log: object | None = None,
    ) -> None:
        self._run_store = run_store or SessionRunStore()
        self._delivery_dispatcher = delivery_dispatcher
        # When wired, the optional ConversationLog
        # ``request_message_retract`` appends a message_redacted event
        # and propagates the redaction to every active dependent run via
        # the log's find_dependents → RetractSignal pipeline.
        self._conversation_log = conversation_log

    def create_run_input_queue(
        self,
        *,
        session_id: str,
        run_id: str,
        revision: int,
        root_turn_id: str | None,
        on_consumed: Callable[[list[TurnSupersession]], Awaitable[None]] | None,
    ) -> RunInputQueue:
        """Bind one safe-boundary queue to an exact active run revision."""

        return RunInputQueue(
            run_store=self._run_store,
            session_id=session_id,
            run_id=run_id,
            revision=revision,
            root_turn_id=root_turn_id,
            on_consumed=on_consumed,
        )

    def request_retract(
        self,
        *,
        session_id: str,
        payload: RetractRequested | None = None,
    ) -> bool:
        """Request retract on the active run for ``session_id``.

        Looks up the active run, then its registered RunControl, then
        fires the bundle's ``retract_signal``. The execution path
        (AgentRunHandler / domain handlers)
        observes the signal on its next iteration boundary or LLM-stream
        chunk and returns a retracted outcome.

        Returns True if a live RunControl was found and signaled.
        Returns False when:
          - no active run exists for the session
          - active run exists but has no registered control (e.g., a
            background-restored run whose control was not bound)
        """
        active_run = self._run_store.get_active_run(session_id)
        if active_run is None:
            return False
        control = self._run_store.get_active_run_control(session_id, active_run.run_id)
        if control is None:
            return False
        control.retract_signal.request(payload)

        # Also retract messages that were already delivered
        # through external channels.
        if self._delivery_dispatcher is not None and session_id and active_run.run_id:
            import asyncio

            async def _retract_delivered_messages() -> None:
                try:
                    await self._delivery_dispatcher.retract_run_deliveries(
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
        """Retract one message across dependent runs.

        Thin wrapper around the internal :meth:`_do_message_retract` so the
        same logic is reachable for callers (``ChatTaskAgent`` and tests).

        See :meth:`_do_message_retract` for the full pipeline contract.
        """
        return await self._do_message_retract(
            session_id=session_id,
            message_id=message_id,
            actor=actor,
            payload=payload,
        )

    async def _do_message_retract(
        self,
        *,
        session_id: str,
        message_id: str,
        actor: str = "system",
        payload: RetractRequested | None = None,
    ) -> bool:
        """Internal: actual cross-run retract work for a single message.

        Distinct from :meth:`request_retract` (which cancels the active
        run): this marks ONE message redacted in the ConversationLog and
        then propagates the retract to every dependent active run.

        Pipeline:
        1. Append a ``message_redacted`` event to the log — the log's
           ``append`` side effect flips ``is_visible=0`` on the target so
           subsequent materializations exclude it.
        2. Ask the log for the runs that consumed the target message_id
           via ``find_dependents``.
        3. For each dependent run, look up its registered RunControl and
           fire ``retract_signal``. Runs whose control is no longer
           registered (e.g., completed runs) are silently skipped — the
           active-run propagation is what carries the cross-run guarantee.

        Returns True if any active dependent run was signaled, False
        otherwise (no log wired, append failed, find_dependents failed,
        or no dependents to signal). Failures in the log calls are
        swallowed so a transient log outage cannot crash the caller.

        Called by ``request_message_retract`` (public entry point).
        """
        if self._conversation_log is None:
            return False
        if not await self._append_message_redaction_event(
            session_id=session_id,
            message_id=message_id,
            actor=actor,
        ):
            return False
        dependents = await self._find_message_dependents(
            session_id=session_id,
            message_id=message_id,
        )
        if dependents is None:
            return False
        return self._signal_dependent_retracts(
            session_id=session_id,
            dependents=dependents,
            payload=payload,
        )

    async def _append_message_redaction_event(
        self,
        *,
        session_id: str,
        message_id: str,
        actor: str,
    ) -> bool:
        try:
            await self._conversation_log.append(
                self._build_message_redacted_event(message_id=message_id, actor=actor),
                session_id=session_id,
            )
            return True
        except Exception:
            logger.warning("ConversationLog.append(message_redacted) failed", exc_info=True)
            return False

    @staticmethod
    def _build_message_redacted_event(*, message_id: str, actor: str) -> Any:
        import time
        import uuid

        from magi_plugin_sdk.conversation import ConversationEvent

        return ConversationEvent(
            event_id=uuid.uuid4().hex,
            event_type="message_redacted",
            timestamp_ms=int(time.time() * 1000),
            actor=actor,
            content=None,
            redacts=message_id,
        )

    async def _find_message_dependents(
        self,
        *,
        session_id: str,
        message_id: str,
    ) -> Any | None:
        try:
            return await self._conversation_log.find_dependents(
                session_id=session_id,
                message_id=message_id,
            )
        except Exception:
            logger.warning("ConversationLog.find_dependents failed", exc_info=True)
            return None

    def _signal_dependent_retracts(
        self,
        *,
        session_id: str,
        dependents: Any,
        payload: RetractRequested | None,
    ) -> bool:
        signaled = 0
        for dep_run_id, _dep_revision in dependents:
            control = self._run_store.get_active_run_control(session_id, dep_run_id)
            if control is None:
                # Completed-run propagation is intentionally a no-op in
                # this MVP — it would need schema changes to flag the
                # past snapshot as ``revision_invalidated``. The active
                # path covers the cross-run guarantee that matters most.
                continue
            try:
                control.retract_signal.request(payload)
                signaled += 1
            except Exception:
                logger.warning(
                    "RetractSignal.request failed for dependent run %s",
                    dep_run_id,
                    exc_info=True,
                )
        return signaled > 0

    def coordinate(self, classified_fact: ClassifiedFact) -> SessionFactDecision:
        """Resolve the visible fact and session-run state for one batch."""
        return self.route(classified_fact)

    def route(self, classified_fact: ClassifiedFact) -> SessionFactDecision:
        """Resolve the planner-facing fact for one classified batch."""
        active_run = self._run_store.get_active_run(classified_fact.session_id)
        if classified_fact.latest_user_payload is not None:
            return self.handle_user_turn(
                classified_fact.latest_user_payload,
                source_fact=classified_fact.latest_user_fact,
            )
        return self._route_non_user_fact(classified_fact, active_run)

    async def aroute(self, classified_fact: ClassifiedFact) -> SessionFactDecision:
        """Async routing facade with no auxiliary model call."""
        active_run = self._run_store.get_active_run(classified_fact.session_id)
        if classified_fact.latest_user_payload is not None:
            return await self.ahandle_user_turn(
                classified_fact.latest_user_payload,
                source_fact=classified_fact.latest_user_fact,
            )
        return self._route_non_user_fact(classified_fact, active_run)

    def _route_non_user_fact(
        self,
        classified_fact: ClassifiedFact,
        active_run: AgentRun | None,
    ) -> SessionFactDecision:
        result_record = self._record_classified_result(
            classified_fact=classified_fact,
            active_run=active_run,
        )
        if result_record is not None and result_record.disposition == RunResultDisposition.STALE:
            return self._stale_result_decision(classified_fact)

        return self._default_fact_decision(classified_fact, active_run)

    def _stale_result_decision(self, classified_fact: ClassifiedFact) -> SessionFactDecision:
        refreshed_run = self._run_store.get_active_run(classified_fact.session_id)
        return SessionFactDecision(
            active_run=refreshed_run,
            planner_fact=classified_fact.latest_result_fact,
            planner_fact_kind=IncomingFactKind.OTHER_FACT,
            planner_user_message=(
                refreshed_run.root_user_message
                if refreshed_run is not None
                else classified_fact.user_message
            ),
            latest_payload=classified_fact.latest_payload,
            user_id=classified_fact.user_id,
            session_id=classified_fact.session_id,
        )

    @staticmethod
    def _default_fact_decision(
        classified_fact: ClassifiedFact,
        active_run: AgentRun | None,
    ) -> SessionFactDecision:
        return SessionFactDecision(
            active_run=active_run,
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
        """Start a root run or queue one ordinary message on the active run."""
        active_run = self._run_store.get_active_run(payload.session_id)
        turn_id = self._resolve_turn_id(payload=payload, source_fact=source_fact)
        if active_run is None or active_run.status == "cancelled":
            return self._start_root_user_turn(
                payload=payload,
                turn_id=turn_id,
                source_fact=source_fact,
            )

        reason = replacement_reason(payload, active_run)
        if reason:
            return self._replace_active_run_message(
                reason=reason,
                payload=payload,
                turn_id=turn_id,
                source_fact=source_fact,
            )
        return self._queue_active_run_message(
            payload=payload, turn_id=turn_id, source_fact=source_fact
        )

    async def ahandle_user_turn(
        self,
        payload: UserMessagePayload,
        *,
        source_fact: FactRecord | None = None,
    ) -> SessionFactDecision:
        """Async facade; routing performs no auxiliary model call."""

        return self.handle_user_turn(payload, source_fact=source_fact)

    def _start_root_user_turn(
        self,
        *,
        payload: UserMessagePayload,
        turn_id: str,
        source_fact: FactRecord | None,
    ) -> SessionFactDecision:
        active_run = self._run_store.create_active_run(
            payload.session_id,
            root_turn_id=turn_id,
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

    def _queue_active_run_message(
        self,
        *,
        payload: UserMessagePayload,
        turn_id: str,
        source_fact: FactRecord | None,
    ) -> SessionFactDecision:
        self._run_store.append_pending_turn(
            payload.session_id,
            turn_id,
            payload.content,
            disposition="message",
        )
        active_run = self._run_store.get_active_run(payload.session_id)
        return SessionFactDecision(
            active_run=active_run,
            planner_fact=source_fact,
            planner_fact_kind=IncomingFactKind.OTHER_FACT,
            planner_user_message=payload.content,
            latest_payload=payload,
            user_id=payload.user_id,
            session_id=payload.session_id,
            run_disposition="message",
        )

    def _replace_active_run_message(
        self,
        *,
        reason: str,
        payload: UserMessagePayload,
        turn_id: str,
        source_fact: FactRecord | None,
    ) -> SessionFactDecision:
        """Queue a new root turn and request cancellation of the current run."""

        current_run = self._run_store.get_active_run(payload.session_id)
        if current_run is None:
            raise RuntimeError("Active run disappeared before replacement")
        self._run_store.append_pending_turn(
            payload.session_id,
            turn_id,
            payload.content,
            disposition=RUN_REPLACE_DISPOSITION,
        )
        active_run = self.request_cancel(
            session_id=payload.session_id,
            requested_by="user",
            reason=reason,
            anchor_turn_id=current_run.root_turn_id,
        )
        return SessionFactDecision(
            active_run=active_run,
            planner_fact=source_fact,
            planner_fact_kind=IncomingFactKind.OTHER_FACT,
            planner_user_message=payload.content,
            latest_payload=payload,
            user_id=payload.user_id,
            session_id=payload.session_id,
            run_disposition=RUN_REPLACE_DISPOSITION,
        )
