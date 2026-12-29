"""Runtime notification helpers for chat post-processing."""

from __future__ import annotations

from typing import Any, Protocol

from magi.core.logger import get_logger

logger = get_logger(__name__)


class TraceSummaryReader(Protocol):
    async def aget_trace_summary(
        self, *, user_id: str, session_id: str, turn_id: str,
    ) -> dict[str, Any] | None: ...


class ChatPostprocessTraceNotificationMixin:
    """Emit runtime notifications for chat outcomes and trace updates."""

    _runtime_notifier: Any
    _trace_read_service: TraceSummaryReader | None

    async def _read_trace_summary(
        self, *, user_id: str, session_id: str, turn_id: str | None,
    ) -> dict[str, Any] | None:
        """A notification never needs the model input or the full trace tree."""
        if self._trace_read_service is None or not turn_id:
            return None
        try:
            summary = await self._trace_read_service.aget_trace_summary(
                user_id=user_id, session_id=session_id, turn_id=turn_id,
            )
        except Exception as exc:
            # A diagnostic read cannot change the delivery of an accepted reply.
            logger.warning("Chat trace summary unavailable", turn_id=turn_id, error_type=type(exc).__name__)
            return None
        return summary if summary and summary.get("turn_id") == turn_id else None

    async def notify_loop_progress(self, payload: dict[str, Any]) -> None:
        """Wake only the trace viewer for a complete turn identity."""
        user_id, session_id, turn_id = payload.get("user_id"), payload.get("session_id"), payload.get("turn_id")
        if not all(isinstance(value, str) and value.strip() for value in (user_id, session_id, turn_id)):
            return
        await self._runtime_notifier.emit_trace_update(
            user_id=user_id, session_id=session_id, turn_id=turn_id,
        )

    async def _emit_context_usage_notification(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str | None,
        context_usage: dict[str, Any],
    ) -> None:
        await self._runtime_notifier.emit_context_usage(
            user_id=user_id,
            session_id=session_id,
            turn_id=turn_id,
            context_usage=context_usage,
        )

    async def emit_execution_control_notification(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str | None,
        run_id: str | None,
        state: str,
        can_cancel: bool,
        label: str | None = None,
    ) -> None:
        try:
            await self._runtime_notifier.emit_execution_control(
                user_id=user_id, session_id=session_id, turn_id=turn_id,
                run_id=run_id, state=state, can_cancel=can_cancel, label=label,
            )
        except Exception as exc:
            # A missed refresh hint cannot undo an accepted state transition.
            logger.warning("Control notification unavailable", run_id=run_id, error_type=type(exc).__name__)


__all__ = ["ChatPostprocessTraceNotificationMixin", "TraceSummaryReader"]
