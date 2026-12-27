"""L6 Memory Layer lifecycle module."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ..bootstrap.lifecycle import LifecycleModule
from ..bootstrap.context import RuntimeBootstrapContext, require_initialized
from ..bootstrap.memory_storage_usage import compose_memory_storage_usage
from ..core.logger import get_logger
from ..llm import get_llm_usage_store
from ..config import get_config
from ..config.models import LLMScenario
from ..llm.scenario_pool import ScenarioLLMPool
from ..utils.runtime import memory_archive_dir
from . import MemoryStoreTuning, UnifiedMemoryStore
from .embedding.embedding_service import MemoryEmbeddingService
from .embedding.factory import build_vector_index_factory
from .assets.sqlite_references import SqliteAssetReferenceRepository
from .manual_entries.asset_ports import ImageAssetRepository
from .manual_entries.asset_store import ManualEntryAssetStore
from .archives.sqlite import SqliteArchiveRepository
from .l3.daily_mood.store import DailyMoodAggregateStore
from .hybrid_retrieval import HybridRetrievalService, RetrievalConfig
from .hybrid_retrieval.model_binding import RetrievalModel
from .hybrid_retrieval.service import build_retrieval_config_from_app_config
from .integration import MemoryIntegrationModule

logger = get_logger(__name__)


class MemoryStoreModule(LifecycleModule):
    """Initialize persistence, memory stores, usage metrics, and memory integration (L6)."""

    def __init__(
        self,
        context: RuntimeBootstrapContext,
        *,
        enable_embedding: bool = True,
        asset_repository: ImageAssetRepository | None = None,
        portrait_projection_refresh_registrar: Callable[[Any], None] | None = None,
        external_source_revisions: Callable[[list[str]], Awaitable[list[tuple[str, str, str]]]] | None = None,
        external_source_cleanup: Callable[[list[str], set[str]], Awaitable[None]] | None = None,
        external_derivation_cleanup: Callable[[list[str]], Awaitable[None]] | None = None,
    ):
        dependencies = [
            "runtime_llm_pool",
            "runtime_configuration",
            "runtime_core_dependencies",
            "runtime_structured_storage",
            "runtime_plugin_system",
            "runtime_message_bus",
        ]
        super().__init__(
            name="runtime_memory",
            dependencies=tuple(dependencies),
        )
        self._context = context
        self._enable_embedding = enable_embedding
        self._asset_repository = asset_repository
        self._portrait_projection_refresh_registrar = portrait_projection_refresh_registrar
        self._external_derivation_cleanup = external_derivation_cleanup
        self._external_source_revisions = external_source_revisions
        self._external_source_cleanup = external_source_cleanup

    async def init(self) -> None:
        config = require_initialized(self._context.core.config, "runtime config")
        runtime_paths = require_initialized(self._context.core.runtime_paths, "runtime paths")
        plugin_projection_service = require_initialized(
            self._context.plugins.plugin_projection_service,
            "plugin projection service",
        )

        recovery_pending = self._context.runtime_commands.full_clear_recovery_pending
        scenario_llm_pool = self._context.llm.scenario_llm_pool
        if not recovery_pending:
            scenario_llm_pool = require_initialized(scenario_llm_pool, "scenario llm pool")
        message_bus = require_initialized(self._context.message_bus.message_bus, "message bus")
        self._context.llm.llm_usage_store = get_llm_usage_store()
        await self._context.llm.llm_usage_store.start()
        logger.info("LLM usage store started")

        memory_config = config.agent.memory
        self._context.memory.unified_memory = self._build_unified_memory_store(
            runtime_paths=runtime_paths,
            scenario_llm_pool=scenario_llm_pool,
            plugin_projection_service=plugin_projection_service,
            memory_config=memory_config,
        )
        if self._portrait_projection_refresh_registrar is not None:
            self._portrait_projection_refresh_registrar(self._context.memory.unified_memory)
        self._context.memory.unified_memory.external_derivation_cleanup = self._external_derivation_cleanup
        self._context.memory.unified_memory.external_source_revisions = self._external_source_revisions
        self._context.memory.unified_memory.external_source_cleanup = self._external_source_cleanup
        await self._context.memory.unified_memory.initialize(
            start_workers=not recovery_pending,
            start_projection_workers=False,
            recover_pending=not recovery_pending,
            restore_runtime_state=not recovery_pending,
        )
        logger.info("UnifiedMemoryStore initialized (L0-L4)")

        message_bus.bind_memory_operation_epoch(
            self._context.memory.unified_memory.memory_operation_epoch
        )
        logger.info("MessageBus memory operation epoch bound")

        await self._start_memory_integration(
            message_bus,
            start=not recovery_pending,
        )
        if not recovery_pending:
            self._context.memory.hybrid_retrieval_service = HybridRetrievalService(
                self._context.memory.unified_memory,
                llm_provider_bridge=None,
                config=RetrievalConfig(
                    intent_decider_llm_enabled=False,
                    intent_shadow_eval_enabled=False,
                    grounding_filter_enabled=False,
                    query_expansion_enabled=False,
                ),
            )

    def _build_unified_memory_store(
        self,
        *,
        runtime_paths: Any,
        scenario_llm_pool: Any,
        plugin_projection_service: Any,
        memory_config: Any,
    ) -> UnifiedMemoryStore:
        embedding_service = self._build_embedding_service(scenario_llm_pool)
        assets = self._asset_repository or ManualEntryAssetStore(media_root=runtime_paths.memory_dir.parent / "media")
        self._context.manual_entries.asset_store = assets
        return UnifiedMemoryStore(
            asset_references=SqliteAssetReferenceRepository(str(runtime_paths.memory_db_path), assets=assets),
            daily_mood=DailyMoodAggregateStore(str(runtime_paths.memory_db_path)),
            archive_repository=SqliteArchiveRepository(
                archive_dir=memory_archive_dir(runtime_paths.memory_dir, memory_config.archive_path),
                memory_db_path=str(runtime_paths.memory_db_path),
            ),
            storage_usage=compose_memory_storage_usage(
                runtime_paths, memory_config,
                require_initialized(self._context.core.config, "configuration").structured_storage,
                current_memory=lambda: get_config().agent.memory,
            ),
            event_repository=require_initialized(
                self._context.memory.event_repository, "memory event repository"
            ),
            l1_db_path=str(runtime_paths.l1_memory_db_path),
            memory_db_path=str(runtime_paths.memory_db_path),
            persist_dir=str(runtime_paths.memory_dir),
            embedding_service=embedding_service,
            vector_index_factory=build_vector_index_factory(
                memory_config.vector_storage,
                l1_db_path=str(runtime_paths.l1_memory_db_path),
                memory_db_path=str(runtime_paths.memory_db_path),
            ),
            scenario_llm_pool=scenario_llm_pool,
            memory_config_getter=lambda: get_config().agent.memory,
            archive_dir_path=memory_config.archive_path,
            enable_l0=memory_config.l0.enabled,
            enable_l1=memory_config.l1.enabled,
            enable_l2=memory_config.l2.enabled,
            enable_l3=memory_config.l3.enabled,
            enable_l4=memory_config.l4.enabled,
            l2_batch_flush_interval_seconds=memory_config.l2.batch_flush_interval_seconds,
            temporal_summary_features_builder=plugin_projection_service.build_temporal_summary_features_async,
            extraction_profile_provider=plugin_projection_service.iter_extraction_profiles,
            tuning=self._build_store_tuning(memory_config),
        )

    def _build_embedding_service(self, scenario_llm_pool: Any) -> MemoryEmbeddingService | None:
        if not self._enable_embedding or self._context.runtime_commands.full_clear_recovery_pending:
            return None
        return MemoryEmbeddingService(scenario_llm_pool)

    def _build_store_tuning(self, memory_config: Any) -> MemoryStoreTuning:
        # Vector initialization is held while full-clear recovery is pending.
        vectors_enabled = (
            self._enable_embedding
            and not self._context.runtime_commands.full_clear_recovery_pending
        )
        return MemoryStoreTuning(
            async_embeddings=memory_config.async_embeddings,
            enable_l1_vectors=memory_config.l1.vectors_enabled and vectors_enabled,
            enable_l2_vectors=memory_config.l2.vectors_enabled and vectors_enabled,
            enable_l3_vectors=memory_config.l3.vectors_enabled and vectors_enabled,
            enable_l4_vectors=memory_config.l4.vectors_enabled and vectors_enabled,
            enable_l3_llm_summary=memory_config.l3.llm_summary_enabled,
            enable_l3_hour_llm_summary=memory_config.l3.hour_llm_summary_enabled,
            l0_checkpoint_interval_seconds=memory_config.l0.checkpoint_interval_seconds,
            temporal_l3_llm_timeout_seconds=memory_config.l3.temporal_llm_timeout_seconds,
            temporal_l3_llm_min_event_count=memory_config.l3.temporal_llm_min_event_count,
        )

    async def _start_memory_integration(
        self,
        message_bus: Any,
        *,
        start: bool = True,
    ) -> None:
        runtime_message_bus = require_initialized(message_bus, "message bus")
        unified_memory = require_initialized(
            self._context.memory.unified_memory,
            "unified memory",
        )
        self._context.memory.memory_integration = MemoryIntegrationModule(
            unified_memory=unified_memory,
            message_bus=runtime_message_bus,
        )
        if start:
            await self._context.memory.memory_integration.start()
            logger.info("MemoryIntegrationModule started")
        else:
            logger.warning("MemoryIntegrationModule held for full-clear recovery")

    async def shutdown(self) -> None:
        if self._context.memory.memory_integration is not None:
            await self._context.memory.memory_integration.stop()
            self._context.memory.memory_integration = None

        if self._context.memory.unified_memory is not None:
            await self._context.memory.unified_memory.shutdown()

        if self._context.llm.llm_usage_store is not None:
            await self._context.llm.llm_usage_store.stop()
            self._context.llm.llm_usage_store = None

        if self._context.message_bus.message_bus is not None:
            self._context.message_bus.message_bus.bind_memory_operation_epoch(None)

        self._context.memory.unified_memory = None
        self._context.manual_entries.asset_store = None
        self._context.memory.user_projection_repositories = None
        self._context.memory.hybrid_retrieval_service = None


class MemoryProcessingModule(LifecycleModule):
    """Activate model-dependent memory projections without reopening storage."""

    def __init__(self, context: RuntimeBootstrapContext) -> None:
        super().__init__(
            name="runtime_memory_processing", dependencies=("runtime_memory", "runtime_llm")
        )
        self._context = context
        self._local_search: HybridRetrievalService | None = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            return
        store = require_initialized(self._context.memory.unified_memory, "unified memory")
        pool = require_initialized(self._context.llm.scenario_llm_pool, "scenario llm pool")
        assisted = self._build_hybrid_retrieval_service(pool)
        if store.l2_pipeline is not None:
            await store.l2_pipeline.start()
        self._local_search = self._context.memory.hybrid_retrieval_service
        self._context.memory.hybrid_retrieval_service = assisted

    async def shutdown(self) -> None:
        if self._local_search is not None:
            self._context.memory.hybrid_retrieval_service = self._local_search
            self._local_search = None
        store = self._context.memory.unified_memory
        if store is not None and store.l2_pipeline is not None:
            await store.l2_pipeline.shutdown()

    def _build_hybrid_retrieval_service(self, scenario_llm_pool: ScenarioLLMPool) -> HybridRetrievalService:
        unified_memory = require_initialized(
            self._context.memory.unified_memory,
            "unified memory",
        )
        # Validate activation before starting projection workers, but keep the pool live.
        scenario_llm_pool.get(LLMScenario.AUXILIARY)
        return HybridRetrievalService(
            unified_memory,
            config_getter=lambda: build_retrieval_config_from_app_config(get_config()),
            llm_provider_bridge=RetrievalModel(lambda: scenario_llm_pool.get(LLMScenario.AUXILIARY)),
        )


class MemoryIngestionSubscriberModule(LifecycleModule):
    """Subscribe MemoryIngestionSubscriber to the runtime event bus."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_memory_ingestion_subscriber",
            dependencies=("runtime_memory", "runtime_message_bus"),
        )
        self._context = context
        self._subscriber: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("Memory ingestion subscriber held for full-clear recovery")
            return
        from .subscribers.memory_ingestion_subscriber import MemoryIngestionSubscriber

        unified_memory = require_initialized(self._context.memory.unified_memory, "unified memory")
        message_bus = require_initialized(self._context.message_bus.message_bus, "message bus")
        self._subscriber = MemoryIngestionSubscriber(
            event_bus=message_bus,
            unified_memory=unified_memory,
        )
        await self._subscriber.start()
        self._context.memory.ingestion_subscriber = self._subscriber
        logger.info("MemoryIngestionSubscriber started")

    async def shutdown(self) -> None:
        if self._subscriber is not None:
            await self._subscriber.stop()
            self._subscriber = None
        self._context.memory.ingestion_subscriber = None


class L1MaintenanceScheduleRegistrationModule(LifecycleModule):
    """Register L1 retention maintenance with the unified scheduler."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_l1_maintenance_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L1 maintenance schedule held for full-clear recovery")
            return
        from .l1.maintenance_schedule import L1MaintenanceScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L1MaintenanceScheduleContrib()
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None


class L2MaintenanceScheduleRegistrationModule(LifecycleModule):
    """Register L2 entity maintenance with the unified scheduler (runtime worker)."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_l2_maintenance_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L2 maintenance schedule held for full-clear recovery")
            return
        from .l2.maintenance_schedule import L2MaintenanceScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L2MaintenanceScheduleContrib()
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None


class L2ConsolidationScheduleRegistrationModule(LifecycleModule):
    """Register L2 episode consolidation with the unified scheduler."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_l2_consolidation_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L2 consolidation schedule held for full-clear recovery")
            return
        from .l2.consolidation_schedule import L2ConsolidationScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L2ConsolidationScheduleContrib()
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None


class L2DeriveScheduleRegistrationModule(LifecycleModule):
    """Register L2 derived-data schedule (interest aggregation + conflict notifications) with the unified scheduler (runtime worker)."""

    def __init__(
        self,
        context: RuntimeBootstrapContext,
        *,
        portrait_refresh_scheduler: Callable[[Any, str], Awaitable[None]] | None = None,
    ):
        super().__init__(
            name="runtime_l2_derive_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._portrait_refresh_scheduler = portrait_refresh_scheduler
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L2 derive schedule held for full-clear recovery")
            return
        from .l2.derive_schedule import L2DeriveScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L2DeriveScheduleContrib(
            portrait_refresh_scheduler=self._portrait_refresh_scheduler,
        )
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None


class L3SummaryScheduleRegistrationModule(LifecycleModule):
    """Register L3 temporal summary cascade with the unified scheduler (runtime worker)."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_l3_summary_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L3 summary schedule held for full-clear recovery")
            return
        from .l3.summary_schedule import L3SummaryScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L3SummaryScheduleContrib()
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None


class L3MaintenanceScheduleRegistrationModule(LifecycleModule):
    """Register L3 summary-retention maintenance with the unified scheduler."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_l3_maintenance_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L3 maintenance schedule held for full-clear recovery")
            return
        from .l3.maintenance_schedule import L3MaintenanceScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L3MaintenanceScheduleContrib()
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None


class L4MaintenanceScheduleRegistrationModule(LifecycleModule):
    """Register L4 procedural-memory maintenance with the unified scheduler (runtime worker)."""

    def __init__(self, context: RuntimeBootstrapContext):
        super().__init__(
            name="runtime_l4_maintenance_scheduler",
            dependencies=(
                "runtime_scheduler",
                "runtime_configuration",
                "runtime_memory",
                "runtime_exports",
            ),
        )
        self._context = context
        self._contrib: Any = None

    async def init(self) -> None:
        if self._context.runtime_commands.full_clear_recovery_pending:
            logger.warning("L4 maintenance schedule held for full-clear recovery")
            return
        from .l4.maintenance_schedule import L4MaintenanceScheduleContrib

        scheduler_service = require_initialized(
            self._context.scheduler.scheduler_service, "scheduler service"
        )
        self._contrib = L4MaintenanceScheduleContrib()
        await self._contrib.register_schedules(scheduler_service)

    async def shutdown(self) -> None:
        if self._contrib is None or self._context.scheduler.scheduler_service is None:
            self._contrib = None
            return
        await self._contrib.unregister_schedules(self._context.scheduler.scheduler_service)
        self._contrib = None
