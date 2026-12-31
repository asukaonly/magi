"""One command boundary for personal items and external suggestions."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import NAMESPACE_URL, uuid5

from ..core.logger import get_logger

from .models import ItemPatch, MutationResult, PersonalItem, TaskMutation, TaskNotFoundError, TaskReference
from .store import PersonalTaskStore
from .watch_models import WatchMutation, WatchMutationResult

logger = get_logger(__name__)


@dataclass(slots=True, repr=False)
class ReminderRegistration:
    """One mutation's receipt, independent of other tasks in a repair pass."""

    item: PersonalItem
    confirmed: bool = False

    def matches(self, item: PersonalItem) -> bool:
        return (
            self.item.user_id == item.user_id and self.item.id == item.id
            and self.item.reminder_revision == item.reminder_revision and self.item.remind_at == item.remind_at
        )


class PersonalTaskService:
    def __init__(self, store: PersonalTaskStore) -> None:
        self.store = store
        self.lock = asyncio.Lock()
        self.on_changed: Callable[[ReminderRegistration | None], Awaitable[None]] | None = None
        self._clearing = False
        self._generation = 0

    async def mutate(
        self,
        user_id: str,
        command: TaskMutation,
        *,
        actor: str,
        references: list[TaskReference] | None = None,
    ) -> MutationResult:
        generation = self._generation
        if self._clearing:
            raise RuntimeError("Personal task writes are paused for data clearing")
        async with self.lock:
            if generation != self._generation:
                raise RuntimeError("Personal task operation crossed a data clear")
            result = await self.store.mutate(user_id, command, actor=actor, references=references)
        return await self._after_commit(user_id, result)

    async def propose(
        self,
        *,
        user_id: str,
        source_key: str,
        title: str,
        body_md: str,
        references: list[TaskReference],
    ) -> MutationResult:
        """Record an explicitly contributed source candidate without creating a commitment."""
        item_id = str(uuid5(NAMESPACE_URL, f"personal-task:{user_id}:{source_key}"))
        generation = self._generation
        if self._clearing:
            raise RuntimeError("Personal task writes are paused for data clearing")
        async with self.lock:
            if generation != self._generation:
                raise RuntimeError("Personal task proposal crossed a data clear")
            try:
                existing = await self.store.get(user_id, item_id)
            except TaskNotFoundError:
                existing = None
            if existing:
                # Source refresh must never overwrite user edits or acceptance.
                return MutationResult(item=existing.item, replayed=True)
            command = TaskMutation(
                request_id=f"source:{item_id}",
                action="create",
                fields=ItemPatch(title=title, body_md=body_md, status="inbox"),
            )
            result = await self.store.mutate(
                user_id,
                command,
                actor="source",
                references=references,
                origin="source",
                assigned_id=item_id,
            )
        return await self._after_commit(user_id, result)

    async def mutate_watch(
        self, user_id: str, command: WatchMutation, *, start_after: int | None, source_bindings: dict[str, str],
    ) -> WatchMutationResult:
        generation = self._generation
        if self._clearing:
            raise RuntimeError("Personal task writes are paused for data clearing")
        async with self.lock:
            if generation != self._generation:
                raise RuntimeError("Attention watch operation crossed a data clear")
            return await self.store.mutate_watch(user_id, command, start_after=start_after, source_bindings=source_bindings)

    async def _after_commit(self, user_id: str, result: MutationResult) -> MutationResult:
        receipt = ReminderRegistration(result.item) if result.item and result.item.remind_at else None
        if self.on_changed:
            try:
                await self.on_changed(receipt)
            except Exception:
                # The mutation is already durable. Reconciliation retries independently;
                # never report a committed change as a failed write.
                logger.warning("Personal reminder reconciliation remains pending", exc_info=True)
                result.reminders_pending = True
        if result.item is not None:
            try:
                result.item = (await self.store.get(user_id, result.item.id)).item
            except TaskNotFoundError:
                result.deleted_ids = [result.item.id]
                result.item = None
        item = result.item
        if item and item.remind_at:
            delivered = item.reminder_revision > 0 and item.reminder_delivered_revision == item.reminder_revision
            result.reminders_pending = not (delivered or (receipt and receipt.confirmed and receipt.matches(item)))
        return result

    @asynccontextmanager
    async def user_content_clear_boundary(self):
        self._clearing = True
        try:
            async with self.lock:
                self._generation += 1
                yield
        finally:
            self._clearing = False


_service: PersonalTaskService | None = None


def bind_personal_task_service(service: PersonalTaskService | None) -> None:
    global _service
    _service = service


def get_personal_task_service() -> PersonalTaskService:
    if _service is None:
        raise RuntimeError("Personal task service is unavailable")
    return _service
