"""Process-local foreground runs. Recovery belongs to the chat delivery ledger."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from time import time
from typing import Protocol
from uuid import uuid4

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt
from magi.agent.task_agents.handlers.run_contracts import (
    AgentRun, PendingTurn, RUN_INPUT_DISPOSITION, RUN_PENDING_DISPOSITIONS, RUN_REPLACE_DISPOSITION,
)
from magi.control.cancel import EventCancelToken
from magi.control.run_control import CancellationRaised, RunControl
from magi_plugin_sdk.run_trigger import RunTrigger


class TurnForgetter(Protocol):
    async def forget_chat_turn(self, *, session_id: str, turn_id: str) -> int: ...


@dataclass(slots=True)
class _LiveRun:
    state: AgentRun
    cancellation: EventCancelToken = field(default_factory=EventCancelToken)
    control: RunControl | None = None


class SessionRunStore:
    """Own typed live state and controls without persisting or restoring either."""

    def __init__(self, *, workbench_store: TurnForgetter | None = None) -> None:
        self._workbench_store = workbench_store
        self._lock = RLock()
        self._runs: dict[str, _LiveRun] = {}

    def create_active_run(
        self,
        session_id: str,
        *,
        root_turn_id: str | None = None,
        root_attempt: ChatInputAttempt | None = None,
        root_user_message: str = "",
        run_id: str | None = None,
        trigger: RunTrigger | None = None,
        revision: int = 0,
    ) -> AgentRun:
        if root_attempt is not None and root_turn_id != root_attempt.turn_id:
            raise ValueError("An admitted run must own its root turn")
        if not session_id.strip() or revision < 0:
            raise ValueError("A session and nonnegative revision are required")
        with self._lock:
            run = AgentRun(
                session_id=session_id, run_id=run_id or uuid4().hex, revision=revision,
                root_turn_id=root_turn_id, root_attempt=root_attempt,
                root_user_message=root_user_message, trigger=deepcopy(trigger),
            )
            self._runs[session_id] = _LiveRun(run)
            return deepcopy(run)

    def get_active_run(self, session_id: str) -> AgentRun | None:
        with self._lock:
            return deepcopy(self._state(session_id))

    def _state(self, session_id: str) -> AgentRun | None:
        live = self._runs.get(session_id)
        return live.state if live is not None else None

    def _owner(self, expected: AgentRun) -> _LiveRun | None:
        run = self._matched_run(expected.session_id, expected.run_id, expected.revision)
        if (
            run is None or run.status == "cancelled"
            or run.root_turn_id != expected.root_turn_id or run.root_attempt != expected.root_attempt
            or (run.trigger.requester if run.trigger else None) != (expected.trigger.requester if expected.trigger else None)
        ):
            return None
        return self._runs[expected.session_id]

    def _matched_run(self, session_id: str, run_id: str | None, revision: int | None) -> AgentRun | None:
        run = self._state(session_id)
        if (
            run is None or (run_id is not None and run_id != run.run_id)
            or (revision is not None and revision != run.revision)
        ):
            return None
        return run

    def append_pending_turn(
        self, session_id: str, attempt: ChatInputAttempt, *, disposition: str = RUN_INPUT_DISPOSITION,
    ) -> PendingTurn:
        with self._lock:
            run = self._state(session_id)
            if run is None or run.status == "cancelled":
                raise ValueError("A live run is required for pending input")
            if attempt.turn_id == run.root_turn_id or disposition not in RUN_PENDING_DISPOSITIONS:
                raise ValueError("Invalid pending turn")
            for pending in run.pending_turns:
                if pending.attempt == attempt:
                    if pending.disposition != disposition:
                        raise ValueError("Admitted command was replayed with a different disposition")
                    return pending
            item = PendingTurn(attempt=attempt, revision=run.revision, disposition=disposition)
            run.pending_turns.append(item)
            run.updated_at = time()
            return item

    def owns_run(self, expected: AgentRun) -> bool:
        with self._lock:
            return self._owner(expected) is not None

    def request_cancel(
        self, expected: AgentRun, *, requested_by: str, reason: str = "user_cancel",
        replacement: ChatInputAttempt | None = None,
    ) -> AgentRun | None:
        """Latch cancellation, any replacement and the exact owner's signal together."""
        with self._lock:
            live = self._owner(expected)
            if live is None or not live.state.root_turn_id:
                return None
            run = live.state
            if replacement is not None:
                self.append_pending_turn(run.session_id, replacement, disposition=RUN_REPLACE_DISPOSITION)
            if run.status != "cancelling":
                run.status = "cancelling"
                run.cancel_reason = reason
                run.cancel_requested_by = requested_by
                run.cancel_anchor_turn_id = run.root_turn_id
                run.cancel_requested_at = run.updated_at = time()
                live.cancellation.cancel(reason)
            return deepcopy(run)

    def complete_active_run_with_pending_inputs(
        self, expected: AgentRun,
    ) -> tuple[bool, list[PendingTurn]]:
        """Transfer current inputs only to the finisher of this exact root."""
        with self._lock:
            live = self._owner(expected)
            if live is None:
                return False, []
            live.control = None
            run = live.state
            pending, run.pending_turns = run.pending_turns, []
            if run.status == "cancelling":
                run.status = "cancelled"
                run.updated_at = time()
            else:
                del self._runs[run.session_id]
            return True, pending

    def _input_owner(
        self, session_id: str, *, run_id: str, revision: int, root: ChatInputAttempt,
    ) -> AgentRun:
        run = self._matched_run(session_id, run_id, revision)
        if run is None or run.status != "running" or run.root_attempt != root:
            raise CancellationRaised("root_superseded")
        return run

    def pending_inputs(
        self, session_id: str, *, run_id: str, revision: int, root: ChatInputAttempt,
    ) -> tuple[ChatInputAttempt, ...]:
        """Read the immutable identities without copying the conversation or origin."""
        with self._lock:
            run = self._input_owner(session_id, run_id=run_id, revision=revision, root=root)
            return tuple(p.attempt for p in run.pending_turns if p.disposition == RUN_INPUT_DISPOSITION)

    def acknowledge_inputs(
        self, session_id: str, *, run_id: str, revision: int, root: ChatInputAttempt,
        attempts: tuple[ChatInputAttempt, ...],
    ) -> None:
        """Drop only the inspected attempts, leaving arrivals during commit in place."""
        with self._lock:
            run = self._input_owner(session_id, run_id=run_id, revision=revision, root=root)
            consumed = frozenset(attempts)
            run.pending_turns = [p for p in run.pending_turns if p.attempt not in consumed]

    async def discard_pending_turn_for_delete(
        self, session_id: str, *, turn_id: str, run_id: str | None, revision: int | None,
    ) -> PendingTurn | None:
        """Forget workbench attention only for an actual removal from this run."""
        with self._lock:
            run = self._matched_run(session_id, run_id, revision)
            if run is None:
                return None
            item = next((p for p in run.pending_turns if p.turn_id == turn_id), None)
            if item is None:
                return None
            run.pending_turns.remove(item)
        if self._workbench_store is not None:
            await self._workbench_store.forget_chat_turn(session_id=session_id, turn_id=turn_id)
        return item

    def register_active_run_control(self, expected: AgentRun, control: RunControl) -> None:
        """Bind signals to their live owner without replacing another execution."""
        with self._lock:
            live = self._owner(expected)
            if live is None or live.state.status != "running":
                raise CancellationRaised("root_superseded")
            if live.control is not None and live.control is not control:
                raise ValueError("The active execution already owns a control")
            control.cancel_token = live.cancellation
            live.control = control

    def get_active_run_control(self, expected: AgentRun) -> RunControl | None:
        with self._lock:
            live = self._owner(expected)
            return live.control if live is not None else None

    def unregister_active_run_control(self, expected: AgentRun, control: RunControl) -> None:
        with self._lock:
            live = self._owner(expected)
            if live is not None and live.control is control:
                live.control = None
