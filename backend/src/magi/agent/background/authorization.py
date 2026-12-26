"""Bind background work to its admitted scope and live trigger owner."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from ..execution.context_fingerprint import stable_hash
from .contracts import BackgroundTask, BackgroundTaskSpec, BackgroundTaskTriggerSource


@dataclass(frozen=True, slots=True)
class LiveGrant:
    """A grant exists only for the exact request in the admitting process."""

    fingerprint: str
    check: Callable[[], Awaitable[None]]


class DispatchAuthority:
    """The trigger owns its work even when its guard is temporarily unavailable."""

    def __init__(self) -> None:
        self._guards: dict[str, Callable[[BackgroundTask], Awaitable[None]]] = {}

    def register(self, trigger_type: str, guard: Callable[[BackgroundTask], Awaitable[None]]) -> None:
        if trigger_type in self._guards:
            raise ValueError("A trigger guard is already registered for this type")
        self._guards[trigger_type] = guard

    def is_managed(self, spec: BackgroundTaskSpec) -> bool:
        trigger_type = spec.trigger.trigger_type if spec.trigger else None
        return (
            spec.execution_preset in {"batch", "scheduled"}
            or spec.trigger_source is BackgroundTaskTriggerSource.SCHEDULE
            or trigger_type in {"batch", "scheduled"}
            or (trigger_type is not None and trigger_type in self._guards)
        )

    async def _verify_trigger(self, task: BackgroundTask) -> None:
        spec = task.spec
        if not self.is_managed(spec):
            return
        trigger = spec.trigger
        if (
            not trigger or trigger.requester != spec.user_id or trigger.trigger_type not in self._guards
            or trigger.trigger_type != spec.execution_preset or spec.allow_memory_lookup
            or (spec.trigger_source is BackgroundTaskTriggerSource.SCHEDULE) != (trigger.trigger_type == "scheduled")
        ):
            raise PermissionError("Background task has no matching trigger authority")
        await self._guards[trigger.trigger_type](task)

    async def admit(self, task: BackgroundTask) -> LiveGrant | None:
        await task.spec.verify_access()
        await self._verify_trigger(task)
        check = task.spec.before_dispatch
        return LiveGrant(stable_hash(task.spec.to_dict()), check) if check else None

    def bind(self, task: BackgroundTask, *, grant: LiveGrant | None) -> None:
        spec = task.spec
        if grant is None and not self.is_managed(spec):
            # A serialized grant alone will fail BackgroundTaskSpec.verify_access.
            return

        async def verify() -> None:
            if grant is not None:
                if not spec.requires_authorization or stable_hash(spec.to_dict()) != grant.fingerprint:
                    raise PermissionError("Background request no longer matches the admitted scope")
                await grant.check()
            elif spec.requires_authorization:
                raise PermissionError("Background authorization expired")
            await self._verify_trigger(task)

        spec.before_dispatch = verify
