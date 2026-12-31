"""Scheduler integration for periodic L2 episode consolidation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import time
from typing import Any

from ...config import get_config
from ...core.logger import get_logger
from ...scheduler.contracts import (
    ScheduledExecutionContext,
    ScheduledExecutionResult,
    ScheduledTargetType,
)
from ...scheduler.service import SchedulerService
from ..provider import get_unified_memory

logger = get_logger(__name__)

SCHEDULE_ID_L2_CONSOLIDATE = "memory-l2-consolidate:global"
TARGET_KEY_L2_CONSOLIDATE = "memory_l2_consolidate"


@dataclass(slots=True)
class _L2ConsolidationStores:
    unified: Any
    cognition_store: Any
    l1_store: Any | None
    l3_store: Any | None


@dataclass(slots=True)
class _EpisodicSummaryStats:
    generated: int = 0
    attempted: int = 0
    deferred: int = 0
    errors: list[str] = field(default_factory=list)


async def handle_l2_consolidation(
    context: ScheduledExecutionContext,
) -> ScheduledExecutionResult:
    """Promote or merge episodes and generate missing episodic summaries."""
    _ = context
    skip_result = _l2_consolidation_skip_result()
    if skip_result is not None:
        return skip_result

    stores_or_skip = _resolve_l2_consolidation_stores()
    if isinstance(stores_or_skip, ScheduledExecutionResult):
        return stores_or_skip
    stores = stores_or_skip

    started = time.monotonic()
    async with stores.unified.memory_operation_guard():
        episode_result = await _run_episode_consolidation(stores.cognition_store)
        if isinstance(episode_result, ScheduledExecutionResult):
            return episode_result

        episodic_summary_stats = await _generate_episodic_summaries(
            stores=stores,
            promoted_episode_ids=list(getattr(episode_result, "promoted_episode_ids", []) or []),
        )
        result = _l2_consolidation_success_result(
            episode_stats=episode_result,
            episodic_summary_stats=episodic_summary_stats,
        )
        result.stats["duration_seconds"] = round(time.monotonic() - started, 3)

    if episodic_summary_stats.deferred > 0 and episodic_summary_stats.generated > 0:
        await _schedule_deferred_summary_backfill()
    return result


def _l2_consolidation_skip_result() -> ScheduledExecutionResult | None:
    memory_cfg = get_config().agent.memory
    if not memory_cfg.l2.enabled:
        return ScheduledExecutionResult(success=True, message="l2_disabled_skip", stats={})
    if not memory_cfg.l2.consolidation_enabled:
        return ScheduledExecutionResult(
            success=True,
            message="l2_consolidation_disabled_skip",
            stats={},
        )
    return None


def _resolve_l2_consolidation_stores() -> _L2ConsolidationStores | ScheduledExecutionResult:
    try:
        unified = get_unified_memory()
    except RuntimeError:
        logger.debug("L2 consolidation skipped: unified memory binding unavailable")
        return ScheduledExecutionResult(
            success=True,
            message="unified_memory_unavailable_skip",
            stats={},
        )

    cognition_store = getattr(
        getattr(unified, "l2_pipeline", None),
        "cognition_store",
        None,
    )
    if cognition_store is None:
        cognition_store = getattr(unified, "l2", None)
    if cognition_store is None:
        return ScheduledExecutionResult(
            success=True,
            message="l2_store_uninitialized_skip",
            stats={},
        )
    return _L2ConsolidationStores(
        unified=unified,
        cognition_store=cognition_store,
        l1_store=getattr(unified, "l1", None),
        l3_store=getattr(unified, "l3", None),
    )


async def _run_episode_consolidation(
    cognition_store: Any,
) -> Any | ScheduledExecutionResult:
    try:
        from .episode_formation import consolidate_episodes

        return await consolidate_episodes(cognition_store)
    except Exception as exc:
        logger.error("L2 episode consolidation failed", error=str(exc))
        return ScheduledExecutionResult(
            success=False,
            message="consolidation_failed",
            stats={"error": str(exc)},
        )


async def _generate_episodic_summaries(
    *,
    stores: _L2ConsolidationStores,
    promoted_episode_ids: list[str],
) -> _EpisodicSummaryStats:
    stats = _EpisodicSummaryStats()
    if stores.l1_store is None or stores.l3_store is None:
        return stats
    try:
        # shortcut: backfill uses the latest 500 active records; add paging for deeper history.
        active = await stores.cognition_store.list_episodes(status="active", limit=500)
        episode_ids = list(dict.fromkeys([*promoted_episode_ids, *(str(item["episode_id"]) for item in active)]))
        summary_result = await stores.l3_store.generate_missing_episodic_summaries(
            l1_store=stores.l1_store,
            l2_store=stores.cognition_store,
            episode_ids=episode_ids,
        )
        stats.generated = int(summary_result.get("generated") or 0)
        stats.attempted = int(summary_result.get("attempted") or 0)
        stats.deferred = int(summary_result.get("deferred") or 0)
        stats.errors = list(summary_result.get("errors") or [])
    except Exception as exc:
        logger.warning("L2 episodic summary generation failed", error=str(exc))
        stats.errors.append(str(exc))
    return stats


def _l2_consolidation_success_result(
    *,
    episode_stats: Any,
    episodic_summary_stats: _EpisodicSummaryStats,
) -> ScheduledExecutionResult:
    errors = list(getattr(episode_stats, "errors", []) or []) + episodic_summary_stats.errors
    return ScheduledExecutionResult(
        success=not errors,
        message="consolidation_partial_failure"
        if errors
        else "consolidation_ok",
        stats={
            **asdict(episode_stats),
            "episodes_promoted": int(episode_stats.promoted),
            "episodes_merged": int(episode_stats.merged),
            "episodes_invalidated": int(episode_stats.invalidated),
            "episodic_summaries_generated": episodic_summary_stats.generated,
            "episodic_summary_errors": episodic_summary_stats.errors,
            "summary_attempted": episodic_summary_stats.attempted,
            "summary_deferred": episodic_summary_stats.deferred,
        },
    )


async def request_l2_consolidation(
    scheduler: SchedulerService,
    *,
    reason: str,
    delay_seconds: float = 30.0,
) -> bool:
    """Coalesce import/manual requests into one bounded scheduled run."""
    if _l2_consolidation_skip_result() is not None:
        return False
    await scheduler.schedule_once_earliest(
        schedule_id="memory-l2-consolidate:requested",
        target_type=ScheduledTargetType.MEMORY_L2_CONSOLIDATE,
        target_key=TARGET_KEY_L2_CONSOLIDATE,
        run_at=time.time() + max(0.0, float(delay_seconds)),
        target_payload={"reason": reason},
    )
    return True


async def _schedule_deferred_summary_backfill() -> bool:
    """Schedule one bounded follow-up when summary backfill deferred remaining episodes."""
    try:
        from ...scheduler.service import _get_scheduler_service

        scheduler = _get_scheduler_service()
    except RuntimeError:
        return False
    try:
        return await request_l2_consolidation(
            scheduler,
            reason="episodic_summary_backfill",
            delay_seconds=60.0,
        )
    except Exception as exc:
        logger.debug("Deferred episodic summary follow-up scheduling skipped: %s", exc)
        return False


class L2ConsolidationScheduleContrib:
    """Registers MEMORY_L2_CONSOLIDATE handler and interval schedule."""

    async def register_schedules(self, scheduler: SchedulerService) -> None:
        scheduler.register_handler(
            ScheduledTargetType.MEMORY_L2_CONSOLIDATE, handle_l2_consolidation
        )
        l2_cfg = get_config().agent.memory.l2
        await scheduler.schedule_interval(
            schedule_id=SCHEDULE_ID_L2_CONSOLIDATE,
            target_type=ScheduledTargetType.MEMORY_L2_CONSOLIDATE,
            target_key=TARGET_KEY_L2_CONSOLIDATE,
            seconds=float(l2_cfg.consolidation_interval_seconds),
            target_payload={},
        )
        logger.info(
            "L2 consolidation schedule registered",
            interval_seconds=l2_cfg.consolidation_interval_seconds,
        )

    async def unregister_schedules(self, scheduler: SchedulerService) -> None:
        await scheduler.unschedule(
            SCHEDULE_ID_L2_CONSOLIDATE,
            target_type=ScheduledTargetType.MEMORY_L2_CONSOLIDATE,
            target_key=TARGET_KEY_L2_CONSOLIDATE,
        )
