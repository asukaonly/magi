"""Runtime notifications for background task state changes."""

from __future__ import annotations

import json
from collections.abc import Callable

from .contracts import BackgroundTask
from .presentation import BackgroundTaskView

from ...core.logger import get_logger
from ...runtime_trace import RuntimeNotificationRecord
from ...runtime_trace.provider import resolve_runtime_trace_store

logger = get_logger(__name__)


async def broadcast_background_task_state_changed(
    task: BackgroundTask, *, can_retry: Callable[[BackgroundTask], bool],
) -> None:
    """Write a background-task state change notification for the UI bridge."""
    try:
        payload = BackgroundTaskView.from_task(task, can_retry=can_retry(task)).model_dump(mode="json")
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Failed to serialize background task", error_type=type(exc).__name__)
        return
    user_id = task.spec.user_id
    session_id = task.spec.session_id
    try:
        store = resolve_runtime_trace_store()
        await store.append_notification(
            RuntimeNotificationRecord(
                notification_id=0,
                channel="background_task_state_changed",
                user_id=user_id,
                session_id=session_id,
                payload_json=json.dumps(payload),
            )
        )
        from ...notifications.actions import materialize_runtime_event
        await materialize_runtime_event(
            channel="background_task_state_changed", user_id=user_id, session_id=session_id, payload=payload,
        )
    except Exception as exc:
        logger.debug(
            "Failed to write background_task_state_changed notification",
            error_type=type(exc).__name__,
        )


__all__ = ["broadcast_background_task_state_changed"]
