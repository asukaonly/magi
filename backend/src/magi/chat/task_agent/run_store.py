"""Process-local foreground runs. Recovery belongs to the chat delivery ledger."""

from __future__ import annotations

from copy import deepcopy
from threading import RLock
from time import time
from typing import Protocol
from uuid import uuid4

from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.run_contracts import (
    AgentRun, PendingTurn, RUN_INPUT_DISPOSITION, RUN_PENDING_DISPOSITIONS, RUN_REPLACE_DISPOSITION,
)
from magi.control.run_control import RunControl
from magi_plugin_sdk.run_trigger import RunTrigger


class TurnForgetter(Protocol):
    async def forget_chat_turn(self, *, session_id: str, turn_id: str) -> int: ...


class SessionRunStore:
    """Own typed live state and controls without persisting or restoring either."""

    def __init__(self, *, workbench_store: TurnForgetter | None = None) -> None:
        self._workbench_store = workbench_store
        self._lock = RLock()
        self._runs: dict[str, AgentRun] = {}
        self._run_controls: dict[tuple[str, str], RunControl] = {}

    def create_active_run(
        self,
        session_id: str,
        *,
        root_turn_id: str | None = None,
        root_user_message: str = "",
        run_id: str | None = None,
        trigger: RunTrigger | None = None,
        revision: int = 0,
    ) -> AgentRun:
        if not session_id.strip() or revision < 0:
            raise ValueError("A session and nonnegative revision are required")
        with self._lock:
            run = AgentRun(
                session_id=session_id, run_id=run_id or uuid4().hex, revision=revision,
                root_turn_id=root_turn_id, root_user_message=root_user_message, trigger=deepcopy(trigger),
            )
            for key in tuple(self._run_controls):
                if key[0] == session_id:
                    del self._run_controls[key]
            self._runs[session_id] = run
            return deepcopy(run)

    def get_active_run(self, session_id: str) -> AgentRun | None:
        with self._lock:
            return deepcopy(self._runs.get(session_id))

    def _matched_run(self, session_id: str, run_id: str | None, revision: int | None) -> AgentRun | None:
        run = self._runs.get(session_id)
        if (
            run is None or (run_id is not None and run_id != run.run_id)
            or (revision is not None and revision != run.revision)
        ):
            return None
        return run

    def append_pending_turn(
        self, session_id: str, turn_id: str, content: str, *, disposition: str = RUN_INPUT_DISPOSITION,
    ) -> PendingTurn:
        with self._lock:
            run = self._runs.get(session_id)
            if run is None or run.status == "cancelled":
                raise ValueError("A live run is required for pending input")
            if not turn_id.strip() or turn_id == run.root_turn_id or disposition not in RUN_PENDING_DISPOSITIONS:
                raise ValueError("Invalid pending turn")
            for pending in run.pending_turns:
                if pending.turn_id == turn_id:
                    if pending.content != content or pending.disposition != disposition:
                        raise ValueError("Pending turn was replayed with different input")
                    return pending
            item = PendingTurn(turn_id=turn_id, content=content, revision=run.revision, disposition=disposition)
            run.pending_turns.append(item)
            run.updated_at = time()
            return item

    def request_cancel(
        self,
        session_id: str,
        *,
        run_id: str,
        revision: int,
        anchor_turn_id: str,
        requested_by: str,
        reason: str = "user_cancel",
        replacement: UserMessagePayload | None = None,
    ) -> tuple[AgentRun, RunControl | None] | None:
        """Latch cancellation, any replacement and the matching control in one critical section."""
        with self._lock:
            run = self._matched_run(session_id, run_id, revision)
            if run is None or run.status == "cancelled" or run.root_turn_id != anchor_turn_id:
                return None
            if replacement is not None:
                if (
                    not replacement.turn_id or replacement.session_id != session_id or not run.trigger
                    or replacement.user_id != run.trigger.requester
                ):
                    raise ValueError("Replacement does not belong to the cancelled run")
                self.append_pending_turn(
                    session_id, replacement.turn_id, replacement.content, disposition=RUN_REPLACE_DISPOSITION,
                )
            if run.status != "cancelling":
                run.status = "cancelling"
                run.cancel_reason = reason
                run.cancel_requested_by = requested_by
                run.cancel_anchor_turn_id = anchor_turn_id
                run.cancel_requested_at = run.updated_at = time()
            return deepcopy(run), self._run_controls.get((session_id, run_id))

    def complete_active_run_with_pending_inputs(
        self, session_id: str, *, run_id: str, revision: int,
    ) -> tuple[bool, list[PendingTurn]]:
        """Transfer pending inputs to exactly one finisher for this run revision."""
        with self._lock:
            run = self._matched_run(session_id, run_id, revision)
            if run is None or run.status == "cancelled":
                return False, []
            self._run_controls.pop((session_id, run_id), None)
            pending, run.pending_turns = run.pending_turns, []
            if run.status == "cancelling":
                run.status = "cancelled"
                run.updated_at = time()
            else:
                del self._runs[session_id]
            return True, pending

    def consume_pending_turns(
        self, session_id: str, *, run_id: str, revision: int, disposition: str,
    ) -> list[PendingTurn]:
        with self._lock:
            run = self._matched_run(session_id, run_id, revision)
            if run is None or run.status != "running":
                return []
            matched = [item for item in run.pending_turns if item.disposition == disposition]
            run.pending_turns = [item for item in run.pending_turns if item.disposition != disposition]
            return matched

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

    def register_active_run_control(self, session_id: str, run_id: str, control: RunControl) -> None:
        with self._lock:
            self._run_controls[(session_id, run_id)] = control

    def get_active_run_control(self, session_id: str, run_id: str) -> RunControl | None:
        with self._lock:
            return self._run_controls.get((session_id, run_id))

    def unregister_active_run_control(self, session_id: str, run_id: str) -> None:
        with self._lock:
            self._run_controls.pop((session_id, run_id), None)
