"""L12 Timeline Domain lifecycle module."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from ..awareness.kg_write_queue import KnowledgeGraphWriteQueue
from ..bootstrap.lifecycle import LifecycleInitDeferred, LifecycleModule
from ..bootstrap.context import RuntimeBootstrapContext, require_initialized
from ..config import get_user_preference
from ..core.logger import get_logger
from ..core.sqlite_reads import share_sqlite_reads
from .service import TimelineService
from .persistence.sqlite_cover import SqliteTimelineCoverRepository

if TYPE_CHECKING:
    from .experiences.scheduler import OrganizationSchedule

logger = get_logger(__name__)


class TimelineModule(LifecycleModule):
    """Initialize TimelineService (L12 - Timeline layer)."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_timeline",
            dependencies=(
                "runtime_memory",
                "runtime_plugin_system",
                "runtime_core_dependencies",
                "runtime_location",
                "runtime_manual_entries",
            ),
        )
        self._context = context

    async def init(self) -> None:
        unified_memory = require_initialized(self._context.memory.unified_memory, "unified memory")
        runtime_paths = require_initialized(self._context.core.runtime_paths, "runtime paths")

        self._context.timeline.timeline_service = TimelineService(
            unified_memory,
            location_resolver=self._context.location.resolver,
            read_batch=share_sqlite_reads,
            manual_entry_asset_store=self._context.manual_entries.asset_store,
            source_objects=self._context.plugins.source_objects,
            cover_repository=SqliteTimelineCoverRepository(db_path=str(runtime_paths.memory_db_path)),
        )
        logger.info("TimelineService initialized (L12)")

    async def shutdown(self) -> None:
        self._context.timeline.timeline_service = None


logger_schedulers = get_logger("magi.timeline.lifecycle.schedulers")


class _MemoryGuardedScheduler:
    """Wrap timeline handlers in the unified memory clear barrier."""

    def __init__(self, scheduler: Any, memory_operation_guard: Any) -> None:
        self._scheduler = scheduler
        self._memory_operation_guard = memory_operation_guard

    def register_handler(self, target_type: Any, handler: Any) -> None:
        async def guarded_handler(context: Any) -> Any:
            async with self._memory_operation_guard():
                return await handler(context)

        self._scheduler.register_handler(target_type, guarded_handler)

    async def schedule_interval(self, **kwargs: Any) -> Any:
        return await self._scheduler.schedule_interval(**kwargs)


class TimelineOrganizationModule(LifecycleModule):
    """Register local history indexing independently of model-backed services."""

    def __init__(self, context: RuntimeBootstrapContext) -> None:
        super().__init__(
            name="runtime_timeline_organization",
            dependencies=("runtime_scheduler", "runtime_memory"),
        )
        self._context = context
        self._schedule: OrganizationSchedule | None = None

    async def init(self) -> None:
        from .experiences.scheduler import OrganizationSchedule

        if self._context.runtime_commands.full_clear_recovery_pending:
            logger_schedulers.warning("Timeline organization held for full-clear recovery")
            return
        memory = require_initialized(self._context.memory.unified_memory, "unified memory")
        if memory.l1 is None or memory.l2 is None:
            raise LifecycleInitDeferred("timeline_organization_storage_disabled")
        scheduler = require_initialized(self._context.scheduler.scheduler_service, "scheduler service")
        self._schedule = OrganizationSchedule(memory)
        await self._schedule.register_schedules(
            _MemoryGuardedScheduler(scheduler, memory.memory_operation_guard)
        )

    async def shutdown(self) -> None:
        scheduler = self._context.scheduler.scheduler_service
        if self._schedule is not None and scheduler is not None:
            await self._schedule.unregister_schedules(scheduler)
        self._schedule = None


@dataclass(frozen=True)
class TimelineSchedulerDependencies:
    """Resolved collaborators for timeline scheduler registration."""

    scheduler_service: Any | None
    l1_store: Any | None
    l2_store: Any | None
    l3_store: Any | None
    daily_mood: Any | None
    media_registry: Any | None
    scenario_pool: Any | None
    ipgeo_source: Any | None


class TimelineSchedulersModule(LifecycleModule):
    """Register the timeline contributors that depend on full runtime exports.

    Depends on:
      - context.scheduler.scheduler_service (SchedulerModule)
      - context.memory.unified_memory (MemoryStoreModule) — provides .l2, .l3 and .daily_mood
      - context.memory.media_source_registry (MediaRegistryModule)
      - context.llm.scenario_llm_pool (LLMRuntime) — for diary narrative client

    If any required dep is missing, the affected contributors are silently
    skipped (with a warning) rather than crashing bootstrap.
    """

    def __init__(self, context: RuntimeBootstrapContext) -> None:
        super().__init__(
            name="runtime_timeline_schedulers",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
                "runtime_location",
            ),
        )
        self._context = context
        self._contribs: list[Any] = []

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger_schedulers.warning("Timeline schedules held for full-clear recovery")
            return
        deps = self._resolve_dependencies()
        if deps.scheduler_service is None:
            logger_schedulers.warning(
                "TimelineSchedulersModule skipped: scheduler_service unavailable"
            )
            return

        await self._register_diary_narrative(deps)
        await self._register_standout_rescoring(deps)
        await self._register_mood_aggregate(deps)
        await self._register_representative_assets(deps)
        await self._register_location_pollers(deps)

    def _resolve_dependencies(self) -> TimelineSchedulerDependencies:
        scheduler_service = getattr(self._context.scheduler, "scheduler_service", None)
        unified = getattr(self._context.memory, "unified_memory", None)
        if scheduler_service is not None:
            if unified is None:
                scheduler_service = None
            else:
                scheduler_service = _MemoryGuardedScheduler(
                    scheduler_service,
                    unified.memory_operation_guard,
                )
        loc = self._context.location
        return TimelineSchedulerDependencies(
            scheduler_service=scheduler_service,
            l1_store=getattr(unified, "l1", None) if unified else None,
            l2_store=getattr(unified, "l2", None) if unified else None,
            l3_store=getattr(unified, "l3", None) if unified else None,
            daily_mood=getattr(unified, "daily_mood", None) if unified else None,
            media_registry=getattr(self._context.memory, "media_source_registry", None),
            scenario_pool=getattr(getattr(self._context, "llm", None), "scenario_llm_pool", None),
            ipgeo_source=getattr(loc, "ipgeo_source", None),
        )

    async def _register_diary_narrative(self, deps: TimelineSchedulerDependencies) -> None:
        from .narrative.scheduler_contrib import DiaryNarrativeSchedulerContrib
        from .narrative.orchestrator import DiaryNarrativeOrchestrator
        from .narrative.llm_client import DiaryNarrativeLLMClient

        if deps.l2_store is None or deps.l3_store is None:
            logger_schedulers.warning(
                "Skipping diary narrative scheduler: l2=%s l3=%s",
                deps.l2_store is not None,
                deps.l3_store is not None,
            )
            return

        llm_client = DiaryNarrativeLLMClient(scenario_llm_pool=deps.scenario_pool)
        orchestrator = DiaryNarrativeOrchestrator(
            memory_boundary=require_initialized(self._context.memory.unified_memory, "unified memory"),
            l2_store=deps.l2_store,
            l3_store=deps.l3_store,
            llm_client=llm_client,
            l1_store=deps.l1_store,
        )
        contrib = DiaryNarrativeSchedulerContrib(orchestrator=orchestrator)
        # The orchestrator guards its evidence reads and writes around the model call.
        scheduler = require_initialized(self._context.scheduler.scheduler_service, "scheduler service")
        await contrib.register_schedules(scheduler)
        self._contribs.append(contrib)
        logger_schedulers.info("Registered TIMELINE_DIARY_NARRATIVE scheduler")

    async def _register_standout_rescoring(self, deps: TimelineSchedulerDependencies) -> None:
        from .standout.scheduler_contrib import StandoutScoringSchedulerContrib

        if deps.l2_store is None or deps.media_registry is None:
            logger_schedulers.warning(
                "Skipping standout scheduler: l2=%s media_registry=%s",
                deps.l2_store is not None,
                deps.media_registry is not None,
            )
            return

        contrib = StandoutScoringSchedulerContrib(
            l2_store=deps.l2_store, media_registry=deps.media_registry
        )
        await contrib.register_schedules(deps.scheduler_service)
        self._contribs.append(contrib)
        logger_schedulers.info("Registered TIMELINE_STANDOUT_RESCORE scheduler")

    async def _register_mood_aggregate(self, deps: TimelineSchedulerDependencies) -> None:
        from .mood.scheduler_contrib import MoodAggregateSchedulerContrib
        from .mood.sample_source import L2ValenceSampleSource

        if deps.l2_store is None or deps.daily_mood is None:
            logger_schedulers.warning(
                "Skipping mood aggregate scheduler: l2=%s daily_mood=%s",
                deps.l2_store is not None,
                deps.daily_mood is not None,
            )
            return

        sample_source = L2ValenceSampleSource(l2_store=deps.l2_store)
        mood_store = deps.daily_mood
        contrib = MoodAggregateSchedulerContrib(sample_source=sample_source, mood_store=mood_store)
        await contrib.register_schedules(deps.scheduler_service)
        self._contribs.append(contrib)
        logger_schedulers.info("Registered TIMELINE_MOOD_AGGREGATE scheduler")

    async def _register_representative_assets(self, deps: TimelineSchedulerDependencies) -> None:
        from ..media.scheduler_contrib import RepresentativeAssetPopulateSchedulerContrib
        from ..media.selector import MediaSelector

        if deps.l2_store is None or deps.media_registry is None:
            logger_schedulers.warning(
                "Skipping representative-asset scheduler: l2=%s media_registry=%s",
                deps.l2_store is not None,
                deps.media_registry is not None,
            )
            return

        selector = MediaSelector(registry=deps.media_registry)
        contrib = RepresentativeAssetPopulateSchedulerContrib(
            l2_store=deps.l2_store, selector=selector
        )
        await contrib.register_schedules(deps.scheduler_service)
        self._contribs.append(contrib)
        logger_schedulers.info("Registered TIMELINE_REPRESENTATIVE_ASSET scheduler")

    async def _register_location_pollers(self, deps: TimelineSchedulerDependencies) -> None:
        from ..location.scheduler_contrib import IPGeoPollSchedulerContrib

        if deps.ipgeo_source is not None:
            contrib = IPGeoPollSchedulerContrib(
                ipgeo_source=deps.ipgeo_source,
                is_enabled=lambda: bool(get_user_preference("ambient_ip_location_enabled", False)),
            )
            await contrib.register_schedules(deps.scheduler_service)
            self._contribs.append(contrib)
            logger_schedulers.info("Registered opt-in LOCATION_IPGEO_POLL scheduler")
        else:
            logger_schedulers.warning(
                "Skipping ipgeo scheduler: location source unavailable",
            )

    async def shutdown(self) -> None:
        scheduler_service = getattr(self._context.scheduler, "scheduler_service", None)
        if scheduler_service is None:
            self._contribs = []
            return
        for contrib in self._contribs:
            try:
                await contrib.unregister_schedules(scheduler_service)
            except Exception as exc:
                logger_schedulers.warning(
                    "Failed to unregister contrib %s: %s", type(contrib).__name__, exc
                )
        self._contribs = []


class KGSubscriberModule(LifecycleModule):
    """Wire KGSubscriber to the runtime event bus."""

    def __init__(self, context: RuntimeBootstrapContext) -> None:
        super().__init__(
            name="runtime_kg_subscriber",
            dependencies=("runtime_message_bus", "runtime_memory"),
        )
        self._context = context
        self._subscriber: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("Knowledge graph subscriber held for full-clear recovery")
            return
        from .subscribers.kg_subscriber import KGSubscriber

        bus = require_initialized(self._context.message_bus.message_bus, "message bus")
        unified_memory = require_initialized(self._context.memory.unified_memory, "unified memory")
        writer = KnowledgeGraphWriteQueue(unified_memory=unified_memory)
        self._subscriber = KGSubscriber(event_bus=bus, kg_writer=writer)
        await self._subscriber.start()
        logger.info("KGSubscriber started")

    async def shutdown(self) -> None:
        if self._subscriber is not None:
            await self._subscriber.stop()
            self._subscriber = None
