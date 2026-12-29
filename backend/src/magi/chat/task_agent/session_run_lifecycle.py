"""Live chat session lifecycle."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt
from magi.agent.runtime.contracts import FactRecord
from magi.control.run_control import RunControl
from magi.control.cancel import SessionRunCancelToken
from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.run_contracts import (
    AgentRun,
    PendingTurn,
)

if TYPE_CHECKING:
    from .run_store import SessionRunStore


class SessionRunLifecycleMixin:
    """Lifecycle operations used by :class:`SessionRunCoordinator`."""

    _run_store: "SessionRunStore"

    def get_active_run(self, session_id: str) -> AgentRun | None:
        """Return the current active run for one session."""
        return self._run_store.get_active_run(session_id)

    def get_run_status(
        self,
        *,
        session_id: str,
        run_id: str | None = None,
        revision: int | None = None,
    ) -> str | None:
        """Return the current status for the requested session run."""
        active_run = self._run_store.get_active_run(session_id)
        if active_run is None:
            return None
        if run_id is not None and active_run.run_id != run_id:
            return None
        if revision is not None and active_run.revision != int(revision):
            return None
        return active_run.status

    def request_cancel(
        self,
        *,
        session_id: str,
        run_id: str,
        revision: int,
        anchor_turn_id: str,
        requested_by: str,
        reason: str = "user_cancel",
        replacement: ChatInputAttempt | None = None,
    ) -> AgentRun | None:
        """Signal the exact cancelled execution and retain a replacement for release."""
        cancelled = self._run_store.request_cancel(
            session_id, run_id=run_id, revision=revision, requested_by=requested_by,
            reason=reason, anchor_turn_id=anchor_turn_id, replacement=replacement,
        )
        if cancelled is None:
            return None
        cancelling_run, control = cancelled
        if control is not None and isinstance(
            control.cancel_token,
            SessionRunCancelToken,
        ):
            control.cancel_token.cancel(reason)
        return cancelling_run

    def complete_run(
        self,
        *,
        session_id: str,
        run_id: str,
        revision: int,
    ) -> bool:
        """Complete the active run if it still matches the expected identity."""
        completed, _ = self.complete_run_with_pending_inputs(
            session_id=session_id,
            run_id=run_id,
            revision=revision,
        )
        return completed

    def complete_run_with_pending_inputs(
        self,
        *,
        session_id: str,
        run_id: str,
        revision: int,
    ) -> tuple[bool, list[PendingTurn]]:
        """Complete one exact run and atomically detach unconsumed inputs."""

        return self._run_store.complete_active_run_with_pending_inputs(
            session_id,
            run_id=run_id,
            revision=revision,
        )

    def register_active_run_control(
        self,
        session_id: str,
        run_id: str,
        control: RunControl,
    ) -> None:
        """Proxy to ``SessionRunStore.register_active_run_control``."""
        self._run_store.register_active_run_control(session_id, run_id, control)

    def get_active_run_control(
        self,
        session_id: str,
        run_id: str,
    ) -> "RunControl | None":
        """Proxy to ``SessionRunStore.get_active_run_control``."""
        return self._run_store.get_active_run_control(session_id, run_id)

    def unregister_active_run_control(
        self,
        session_id: str,
        run_id: str,
    ) -> None:
        """Proxy to ``SessionRunStore.unregister_active_run_control``."""
        self._run_store.unregister_active_run_control(session_id, run_id)

    def _resolve_turn_id(
        self,
        *,
        payload: UserMessagePayload,
        source_fact: FactRecord | None,
    ) -> str:
        if payload.turn_id:
            return payload.turn_id
        if isinstance(source_fact, FactRecord) and source_fact.correlation_id:
            return source_fact.correlation_id
        return uuid4().hex
