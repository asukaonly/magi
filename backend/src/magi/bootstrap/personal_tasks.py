"""Wire personal reminders to the existing scheduler and notification center."""

from __future__ import annotations

import asyncio
import json
import time

from ..core.logger import get_logger
from ..identity.defaults import CANONICAL_LOCAL_USER
from ..notifications.service import _emit_notification_added_signal
from ..notifications.store import NotificationRow, get_notification_store
from ..personal_tasks.models import PersonalItem, TaskNotFoundError
from ..personal_tasks.service import ReminderRegistration, get_personal_task_service
from ..personal_tasks.store import time_epoch
from ..scheduler.contracts import (
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
)
from .context import RuntimeBootstrapContext, require_initialized
from .lifecycle import LifecycleModule

logger = get_logger(__name__)
_PREFIX = "personal-task:"
_RECONCILE = "personal-task-reconcile"
_REPAIR_INTERVAL = 3600
_RETRY_INTERVAL = 30
_DELIVERY_GRACE_SECONDS = 300


class PersonalTaskRemindersModule(LifecycleModule):
    def __init__(self, context: RuntimeBootstrapContext) -> None:
        super().__init__(
            name="runtime_personal_task_reminders",
            dependencies=("runtime_personal_tasks", "runtime_scheduler", "runtime_trace"),
        )
        self._context = context
        self._sync_lock = asyncio.Lock()
        self._hourly_repair_registered = False
        self._retry_task: asyncio.Task[None] | None = None
        self._stopping = False

    async def init(self) -> None:
        self._scheduler = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler"
        )
        self._service = get_personal_task_service()
        self._notifications = get_notification_store()
        self._scheduler.register_handler(ScheduledTargetType.PERSONAL_TASK_REMINDER, self._fire)
        self._scheduler.register_handler(
            ScheduledTargetType.PERSONAL_TASK_RECONCILE, self._reconcile_tick
        )
        if self._context.runtime_commands.full_clear_recovery_pending:
            return
        self._stopping = False
        self._service.on_changed = self.reconcile
        try:
            await self.reconcile()
        except Exception:
            logger.warning("Startup reminder reconciliation will retry", exc_info=True)

    async def shutdown(self) -> None:
        self._stopping = True
        self._service.on_changed = None
        await self._cancel_retry()
        async with self._sync_lock:
            self._hourly_repair_registered = False

    async def _eligible(self, item: PersonalItem) -> bool:
        if item.status not in {"active", "waiting"} or item.remind_at is None:
            return False
        if item.parent_id:
            try:
                parent = (await self._service.store.get(item.user_id, item.parent_id)).item
            except TaskNotFoundError:
                return False
            if not parent.permits_child_reminders:
                return False
        return True

    async def reconcile(self, receipt: ReminderRegistration | None = None) -> None:
        """Repair desired reminders after commits or crashes without a second queue."""
        async with self._sync_lock, self._service.lock:
            if self._stopping:
                return
            try:
                await self._repair_reminders(receipt)
                if not self._hourly_repair_registered:
                    await self._register_hourly_repair()
            except Exception:
                if not self._stopping and self._retry_task is None:
                    self._retry_task = asyncio.create_task(self._retry_until_repaired())
                raise
            await self._cancel_retry()

    async def _retry_until_repaired(self) -> None:
        try:
            while True:
                await asyncio.sleep(_RETRY_INTERVAL)
                try:
                    await self.reconcile()
                except Exception:
                    logger.warning("Personal reminder retry remains pending", exc_info=True)
                else:
                    return
        finally:
            if self._retry_task is asyncio.current_task():
                self._retry_task = None

    async def _cancel_retry(self) -> None:
        task = self._retry_task
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._retry_task = None

    async def _register_hourly_repair(self) -> None:
        await self._scheduler.schedule_interval(
            schedule_id=_RECONCILE,
            target_type=ScheduledTargetType.PERSONAL_TASK_RECONCILE,
            target_key=_RECONCILE,
            seconds=_REPAIR_INTERVAL,
            target_payload={},
            metadata={"owner_kind": "system"},
        )
        self._hourly_repair_registered = True

    async def _repair_reminders(self, receipt: ReminderRegistration | None) -> None:
        registration_error: Exception | None = None
        items = {item.id: item for item in await self._service.store.reminder_items()}
        schedules = {
            s.schedule_id: s
            for s in await self._scheduler.repository.list_schedules(enabled_only=False)
            if s.target_type is ScheduledTargetType.PERSONAL_TASK_REMINDER
        }
        for schedule_id, schedule in schedules.items():
            item = items.get(schedule.target_key)
            if (
                item is None
                or not await self._eligible(item)
                or schedule.target_payload.get("revision") != item.reminder_revision
            ):
                await self._scheduler.unschedule(schedule_id)
        for item in items.values():
            run_at = time_epoch(item.remind_at, item.timezone)
            if (
                await self._eligible(item)
                and run_at is not None
                and run_at >= time.time() - _DELIVERY_GRACE_SECONDS
                and item.reminder_delivered_revision != item.reminder_revision
            ):
                schedule_id = f"{_PREFIX}{item.id}:{item.reminder_revision}"
                requested = receipt if receipt and receipt.matches(item) else None
                if requested or schedule_id not in schedules or item.reminder_synced_revision != item.reminder_revision:
                    try:
                        await self._scheduler.schedule_once(
                            schedule_id=schedule_id,
                            target_type=ScheduledTargetType.PERSONAL_TASK_REMINDER,
                            target_key=item.id,
                            run_at=run_at,
                            target_payload={
                                "user_id": item.user_id,
                                "item_id": item.id,
                                "revision": item.reminder_revision,
                            },
                            metadata={"owner_kind": "personal_task"},
                        )
                    except Exception as exc:
                        logger.warning(
                            "Personal reminder registration remains pending",
                            item_id=item.id,
                            exc_info=True,
                        )
                        if registration_error is None:
                            registration_error = exc
                        continue
                    if requested:
                        requested.confirmed = True
            if item.reminder_synced_revision != item.reminder_revision:
                await self._service.store.mark_reminder(item)
        notifications = await asyncio.to_thread(
            self._notifications.list_by_kind,
            user_id=str(CANONICAL_LOCAL_USER),
            kind="personal_task_reminder",
        )
        for notification in notifications:
            if notification.kind != "personal_task_reminder":
                continue
            payload = json.loads(notification.payload_json)
            try:
                item = (
                    await self._service.store.get(
                        notification.user_id, str(payload.get("personal_item_id", ""))
                    )
                ).item
                obsolete = not await self._eligible(
                    item
                ) or item.reminder_revision != payload.get("revision")
            except TaskNotFoundError:
                obsolete = True
            if obsolete:
                await asyncio.to_thread(
                    self._notifications.delete_by_dedupe,
                    user_id=notification.user_id,
                    kind=notification.kind,
                    dedupe_key=notification.dedupe_key,
                )

        if registration_error is not None:
            raise registration_error

    async def _reconcile_tick(self, context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        await self.reconcile()
        return ScheduledExecutionResult(success=True)

    async def _fire(self, context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        payload = context.schedule.target_payload
        async with self._service.lock:
            try:
                item = (
                    await self._service.store.get(str(payload["user_id"]), str(payload["item_id"]))
                ).item
            except TaskNotFoundError:
                return ScheduledExecutionResult(success=True, message="personal_item_deleted")
            if item.reminder_revision != payload.get("revision") or not await self._eligible(item):
                return ScheduledExecutionResult(success=True, message="personal_reminder_obsolete")
            if item.reminder_delivered_revision == item.reminder_revision:
                return ScheduledExecutionResult(
                    success=True, message="personal_reminder_already_delivered"
                )
            due = time_epoch(item.remind_at, item.timezone)
            if due is None or time.time() < due:
                return ScheduledExecutionResult(success=True, message="personal_reminder_not_due")
            if time.time() - due > _DELIVERY_GRACE_SECONDS:
                return ScheduledExecutionResult(
                    success=True, message="personal_reminder_missed_while_offline"
                )
            await asyncio.to_thread(
                self._notifications.insert_once,
                NotificationRow(
                    user_id=item.user_id,
                    kind="personal_task_reminder",
                    dedupe_key=f"{_PREFIX}{item.id}:{item.reminder_revision}",
                    title=item.title,
                    body=item.title,
                    payload_json=json.dumps(
                        {"personal_item_id": item.id, "revision": item.reminder_revision}
                    ),
                ),
            )
            await self._service.store.mark_reminder(item, delivered=True)
        await _emit_notification_added_signal(
            user_id=item.user_id,
            unread_count=await asyncio.to_thread(self._notifications.unread_count, item.user_id),
        )
        return ScheduledExecutionResult(success=True, message="personal_reminder_delivered")
