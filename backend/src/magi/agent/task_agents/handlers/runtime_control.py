"""Runtime control helpers for chat function-calling execution."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ....agent.background.contracts import BackgroundTaskTriggerSource
from ....core.logger import get_logger
from ..common import AgentRunExecutionResult, ExecutionResult, PreparedAgentRunRequest

if TYPE_CHECKING:
    from magi_plugin_sdk.run_trigger import RunTrigger

logger = get_logger(__name__)


class FunctionCallingRuntimeControlMixin:
    """Background dispatch, detach handoff, and cancellation helpers."""

    _deps: Any

    async def _maybe_handoff_detached_outcome(
        self,
        request: PreparedAgentRunRequest,
        result: ExecutionResult,
    ) -> ExecutionResult | None:
        """Launch detached results in the background when possible."""
        launch_service = self._deps.background_launch_service
        if launch_service is None:
            return None
        if not isinstance(result, AgentRunExecutionResult):
            return None
        execution_outcome = result.execution_outcome
        if not isinstance(execution_outcome, dict):
            return None
        if execution_outcome.get("status") != "detached":
            return None
        checkpoint = execution_outcome.get("snapshot")
        if not isinstance(checkpoint, dict):
            return None
        # ADR-0004 P3: the detaching run carries a typed RunTrigger describing
        # its origin (e.g. weixin/iMessage). Hand it to the background spec so a
        # completed task can be delivered back to that channel, and derive the
        # coarse trigger_source from it instead of the blanket MANUAL.
        run_trigger = self._resolve_run_trigger(
            str(getattr(request.context, "session_id", "") or "").strip()
        )
        try:
            return await launch_service.enqueue_from_request(
                request,
                trigger_source=BackgroundTaskTriggerSource.from_trigger(run_trigger),
                trigger=run_trigger,
                agent_run_checkpoint=dict(checkpoint),
            )
        except Exception as exc:  # noqa: BLE001 - degrade safe: surface detach
            logger.warning(
                "detach hand-off failed; keeping detached outcome visible | "
                "user_id=%s error=%s",
                request.context.user_id,
                exc,
            )
            return None

    def _resolve_run_trigger(self, session_id: str) -> "RunTrigger | None":
        """Best-effort fetch of the active run's origin ``RunTrigger``.

        Returns ``None`` when no coordinator is wired, no active run exists, or
        the run has no trigger. Defensive lookup keeps provenance failures from
        breaking the detach hand-off.
        """
        if not session_id:
            return None
        coordinator = getattr(self._deps, "session_run_coordinator", None)
        get_active_run = getattr(coordinator, "get_active_run", None)
        if not callable(get_active_run):
            return None
        try:
            active_run = get_active_run(session_id)
        except Exception as exc:  # noqa: BLE001 - provenance is best-effort
            logger.warning(
                "active-run trigger lookup failed; detaching without trigger | "
                "session_id=%s error=%s",
                session_id,
                exc,
            )
            return None
        return getattr(active_run, "trigger", None)


__all__ = ["FunctionCallingRuntimeControlMixin"]
