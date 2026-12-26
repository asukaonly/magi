"""Active-run detach and pending-input deletion helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING

from magi.control.run_control import DetachRequested
from magi.agent.task_agents.handlers.run_contracts import AgentRun, PendingTurn

if TYPE_CHECKING:
    from .run_store import SessionRunStore


class SessionRunTurnQueueMixin:
    """Control helpers for :class:`SessionRunCoordinator`."""

    _run_store: "SessionRunStore"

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
        normalized_session_id = str(session_id or "").strip()
        if not normalized_session_id:
            return None
        active_run = self._run_store.get_active_run(normalized_session_id)
        if (
            active_run is None or active_run.status != "running"
            or active_run.trigger is None or active_run.trigger.requester != user_id
            or (anchor_turn_id is not None and active_run.root_turn_id != anchor_turn_id)
        ):
            return None
        control = self._run_store.get_active_run_control(normalized_session_id, active_run.run_id)
        if control is None or control.detach_signal is None or control.retract_signal.is_requested():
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
