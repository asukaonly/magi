"""Product destinations and important-event materialization for the inbox."""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict

from ..i18n import t
from .store import NotificationRow, NotificationStore, get_notification_store


class NotificationTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["chat", "task", "memory", "extensions"]
    id: str | None = None


def notification_target(row: NotificationRow) -> NotificationTarget | None:
    payload = json.loads(row.payload_json or "{}")
    if row.kind in {"interaction_required", "background_task_finished"}:
        session = payload.get("session_id")
        if isinstance(session, str) and session:
            return NotificationTarget(kind="chat", id=session)
        schedule_id = payload.get("schedule_id")
        if isinstance(schedule_id, str) and schedule_id:
            return NotificationTarget(kind="task", id=schedule_id)
    if row.kind == "personal_task_reminder":
        item = payload.get("personal_item_id")
        if isinstance(item, str) and item:
            return NotificationTarget(kind="task", id=item)
    if payload.get("conflict_type") == "profile_conflict":
        return NotificationTarget(kind="memory")
    if row.kind == "suggestion":
        return NotificationTarget(kind="extensions")
    return None


def materialize_event(
    store: NotificationStore, *, channel: str, user_id: str, session_id: str, payload: dict,
) -> bool:
    if not user_id or not session_id:
        return False
    request = payload.get("request_id")
    if channel in {"control.ask.answered", "control.permission.resolved"} and request:
        row = store.find_active_by_dedup(user_id, "interaction_required", f"{session_id}:{request}")
        if row:
            store.mark_actioned(row.id)
        return row is not None
    if channel in {"control.ask.requested", "control.permission.requested"} and request:
        kind, key = "interaction_required", f"{session_id}:{request}"
        title = "Magi needs your input"
        body = "Open the conversation to review the current request."
    elif channel == "background_task_state_changed" and payload.get("status") in {"succeeded", "partial", "failed"}:
        task = payload.get("task_id")
        if not task:
            return False
        kind, key = "background_task_finished", f"{task}:{payload.get('attempt_index', 0)}"
        title = t(f"background_tasks.inbox.{payload['status']}")
        body = str(payload.get("spec", {}).get("title") or title)
    else:
        return False
    store.insert_once(NotificationRow(
        user_id=user_id, kind=kind, dedupe_key=key, title=title, body=body,
        payload_json=json.dumps({"session_id": session_id}),
    ))
    return True


async def materialize_runtime_event(*, channel: str, user_id: str, session_id: str, payload: dict) -> None:
    from .service import _emit_notification_added_signal
    from ..identity.defaults import CANONICAL_LOCAL_USER

    # Control events may omit an owner; the service has one canonical local owner.
    user_id = user_id or str(CANONICAL_LOCAL_USER)
    store = get_notification_store()
    changed = await asyncio.to_thread(
        materialize_event, store, channel=channel, user_id=user_id, session_id=session_id, payload=payload,
    )
    if changed:
        await _emit_notification_added_signal(
            user_id=user_id, unread_count=await asyncio.to_thread(store.unread_count, user_id),
        )


_SCHEDULE_DISPATCH_FAILURE_REASONS = frozenset({"workspace_unavailable", "execution_blocked"})


def materialize_scheduled_dispatch_failure(
    store: NotificationStore,
    *,
    user_id: str,
    schedule_id: str,
    display_title: str | None,
    triggered_at: float,
    reason_code: str,
    session_id: str | None = None,
) -> bool:
    """Record a safe, user-visible inbox alert when an automatic schedule cannot enqueue."""
    if not user_id or not schedule_id:
        return False
    safe_reason = reason_code if reason_code in _SCHEDULE_DISPATCH_FAILURE_REASONS else "execution_blocked"
    title = t("schedules.inbox.dispatch_failed", fallback="Scheduled task could not run")
    reason_text = t(
        f"schedules.inbox.{safe_reason}",
        fallback=(
            "The bound workspace folder is no longer available."
            if safe_reason == "workspace_unavailable"
            else "The scheduled task could not be started."
        ),
    )
    clean_title = str(display_title or "").strip()
    body = f"{clean_title}: {reason_text}" if clean_title else reason_text
    payload: dict[str, str] = {"schedule_id": schedule_id, "reason_code": safe_reason}
    clean_session = str(session_id or "").strip()
    if clean_session:
        payload["session_id"] = clean_session
    store.insert_once(
        NotificationRow(
            user_id=user_id,
            kind="background_task_finished",
            dedupe_key=f"scheduled-dispatch-failed:{schedule_id}:{int(triggered_at)}",
            title=title,
            body=body,
            payload_json=json.dumps(payload, ensure_ascii=False),
        )
    )
    return True


async def notify_scheduled_dispatch_failure(
    *,
    user_id: str,
    schedule_id: str,
    display_title: str | None,
    triggered_at: float,
    reason_code: str,
    session_id: str | None = None,
) -> None:
    """Persist a scheduled dispatch failure alert and emit the live bell update."""
    from .service import _emit_notification_added_signal
    from ..identity.defaults import CANONICAL_LOCAL_USER

    owner = user_id or str(CANONICAL_LOCAL_USER)
    store = get_notification_store()
    changed = await asyncio.to_thread(
        materialize_scheduled_dispatch_failure,
        store,
        user_id=owner,
        schedule_id=schedule_id,
        display_title=display_title,
        triggered_at=triggered_at,
        reason_code=reason_code,
        session_id=session_id,
    )
    if changed:
        await _emit_notification_added_signal(
            user_id=owner,
            unread_count=await asyncio.to_thread(store.unread_count, owner),
        )
