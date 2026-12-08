"""Debounced refresh scheduling for product-facing user portrait projections."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .correction_derivation import (
    register_user_profile_correction_derivation_handlers,
)
from .portrait_projection_builder import UserPortraitProjectionBuilder
from .ports import UserProjectionRepositories
from .projection_builder import UserProfileProjectionBuilder
from .projection_freshness import profile_projection_is_stale
from .query_service import UserProfileQueryService

logger = logging.getLogger(__name__)

DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS = 120.0

RefreshCallback = Callable[[str], Awaitable[None]]
SleepCallback = Callable[[float], Awaitable[None]]
DelaySeconds = float | Callable[[], float]


class UserPortraitProjectionScheduler:
    """Coalesce assertion-driven portrait refresh requests per user."""

    def __init__(
        self,
        *,
        refresh_callback: RefreshCallback,
        delay_seconds: DelaySeconds = DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS,
        sleep: SleepCallback = asyncio.sleep,
    ) -> None:
        self._refresh_callback = refresh_callback
        self._delay_seconds = delay_seconds
        self._sleep = sleep
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._lock = asyncio.Lock()
        self._dirty: set[str] = set()

    async def schedule_assertion_change(self, assertion: Any) -> None:
        """Schedule a refresh when the changed assertion belongs to a local user."""
        user_id = _user_id_from_assertion(assertion)
        if user_id is None:
            return
        await self.schedule_user(user_id)

    async def schedule_user(self, user_id: str) -> None:
        """Coalesce changes within a bounded refresh window for one user."""
        clean_user_id = str(user_id or "").strip()
        if not clean_user_id:
            return
        async with self._lock:
            self._dirty.add(clean_user_id)
            existing = self._tasks.get(clean_user_id)
            if existing is not None and not existing.done():
                return
            self._tasks[clean_user_id] = asyncio.create_task(
                self._run_refreshes(clean_user_id),
            )

    async def wait_idle(self) -> None:
        """Wait until all currently queued refreshes finish."""
        while True:
            async with self._lock:
                tasks = [task for task in self._tasks.values() if not task.done()]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    async def shutdown(self) -> None:
        """Cancel pending refreshes during runtime shutdown."""
        async with self._lock:
            tasks = list(self._tasks.values())
            self._tasks.clear()
            self._dirty.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_refreshes(self, user_id: str) -> None:
        current_task = asyncio.current_task()
        try:
            while True:
                delay = max(0.0, self._current_delay_seconds())
                if delay:
                    await self._sleep(delay)
                self._dirty.discard(user_id)
                try:
                    await self._refresh_callback(user_id)
                except Exception:
                    logger.exception("User portrait projection refresh failed", extra={"user_id": user_id})
                if user_id not in self._dirty:
                    return
        finally:
            # No await between checking the dirty flag and retiring this worker.
            if self._tasks.get(user_id) is current_task:
                self._tasks.pop(user_id, None)
                self._dirty.discard(user_id)

    def _current_delay_seconds(self) -> float:
        value = self._delay_seconds() if callable(self._delay_seconds) else self._delay_seconds
        try:
            return float(value)
        except (TypeError, ValueError):
            return DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS


async def schedule_portrait_projection_refresh_after_assertion_change(
    unified_memory: Any,
    assertion: Any,
) -> None:
    """Schedule a debounced portrait projection refresh for a changed assertion."""
    scheduler = get_portrait_projection_scheduler(unified_memory)
    if scheduler is None:
        return
    await scheduler.schedule_assertion_change(assertion)


async def schedule_portrait_projection_refresh(
    unified_memory: Any,
    user_id: str,
) -> None:
    """Schedule a debounced portrait refresh for one known local user."""
    scheduler = get_portrait_projection_scheduler(unified_memory)
    if scheduler is None:
        return
    await scheduler.schedule_user(user_id)


def register_l2_portrait_projection_refresh(
    unified_memory: Any, *, repositories: UserProjectionRepositories,
) -> None:
    """Attach user-profile derivations and portrait refreshes to L2."""
    register_user_profile_correction_derivation_handlers(unified_memory, repositories=repositories)
    _build_portrait_projection_scheduler(unified_memory, repositories=repositories)
    l2 = getattr(unified_memory, "l2", None)
    if l2 is None or not hasattr(l2, "set_assertion_change_callback"):
        return

    async def callback(assertion: Any) -> None:
        await schedule_portrait_projection_refresh_after_assertion_change(
            unified_memory,
            assertion,
        )

    l2.set_assertion_change_callback(callback)


def get_portrait_projection_scheduler(unified_memory: Any) -> UserPortraitProjectionScheduler | None:
    """Return the runtime scheduler for one unified memory instance."""
    if unified_memory is None:
        return None
    existing = getattr(unified_memory, "_portrait_projection_scheduler", None)
    if isinstance(existing, UserPortraitProjectionScheduler):
        return existing

    return None


def _build_portrait_projection_scheduler(
    unified_memory: Any, *, repositories: UserProjectionRepositories,
) -> UserPortraitProjectionScheduler | None:
    l2 = getattr(unified_memory, "l2", None)
    if l2 is None:
        return None

    async def refresh(user_id: str) -> None:
        profile_repository = repositories.profile
        profile_service = UserProfileQueryService(
            repository=profile_repository,
            builder=UserProfileProjectionBuilder(l2),
        )
        profile_projection = await profile_service.get_current_profile(user_id)
        if await profile_projection_is_stale(
            profile_projection,
            user_id=user_id,
            l2_store=l2,
        ):
            raise RuntimeError("User profile projection remained stale after refresh")
        projection = await UserPortraitProjectionBuilder(
            l2,
            profile_projection=profile_projection,
        ).build(user_id)
        await repositories.portrait.upsert(projection)

    scheduler = UserPortraitProjectionScheduler(
        refresh_callback=refresh,
        delay_seconds=lambda: _configured_delay_seconds(unified_memory),
    )
    unified_memory._portrait_projection_scheduler = scheduler
    return scheduler


def _configured_delay_seconds(unified_memory: Any) -> float:
    getter = getattr(unified_memory, "_memory_config_getter", None)
    if callable(getter):
        try:
            return float(
                getattr(
                    getattr(getter(), "l2", None),
                    "portrait_projection_refresh_delay_seconds",
                    DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS,
                )
            )
        except Exception:
            return DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS
    return DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS


def _user_id_from_assertion(assertion: Any) -> str | None:
    if not isinstance(assertion, dict):
        return None
    if str(assertion.get("entity_type") or "") != "user":
        return None
    entity_id = str(assertion.get("entity_id") or "")
    if not entity_id.startswith("user:"):
        return None
    user_id = entity_id.split(":", 1)[1].strip()
    return user_id or None


__all__ = [
    "DEFAULT_PORTRAIT_REFRESH_DELAY_SECONDS",
    "UserPortraitProjectionScheduler",
    "get_portrait_projection_scheduler",
    "register_l2_portrait_projection_refresh",
    "schedule_portrait_projection_refresh",
    "schedule_portrait_projection_refresh_after_assertion_change",
]
