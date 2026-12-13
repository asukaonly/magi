"""Incremental, restart-safe indexing under the existing memory clear guard."""

from typing import Any

from ...identity import CANONICAL_LOCAL_USER
from ...memory.application_errors import MemoryApplicationError
from ...memory.l3.curated_reviews import ReviewStore
from ...memory.personal_history import PersonalHistory
from ...scheduler.contracts import (
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
)
from .suggestions import refresh

_TARGET = ScheduledTargetType.TIMELINE_ORGANIZATION


class OrganizationSchedule:
    def __init__(self, memory: Any) -> None:
        self.memory = memory

    async def register_schedules(self, scheduler: Any) -> None:
        scheduler.register_handler(_TARGET, self.handle)
        await scheduler.schedule_interval(
            schedule_id=_TARGET.value,
            target_type=_TARGET,
            target_key=_TARGET.value,
            seconds=30.0,
            target_payload={},
        )

    async def unregister_schedules(self, scheduler: Any) -> None:
        await scheduler.unschedule(_TARGET.value, target_type=_TARGET, target_key=_TARGET.value)

    async def handle(self, context: ScheduledExecutionContext) -> ScheduledExecutionResult:
        history = PersonalHistory(
            self.memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner"
        )
        try:
            await refresh(history, batches=4)
            # Only explicitly requested reviews are queued. Bound each tick to one model request.
            await ReviewStore(self.memory.l2.db_path, history.user_id).process(history)
        except MemoryApplicationError as exc:
            return ScheduledExecutionResult(success=False, message=exc.reason)
        return ScheduledExecutionResult(success=True)
