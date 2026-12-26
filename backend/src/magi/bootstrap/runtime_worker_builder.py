"""Bootstrap builder for runtime-worker modules."""

from __future__ import annotations

from .speech_runtime import synthesize_delivery

from .structured_storage import StructuredStorageModule
from .storage_plugins import StoragePluginBootstrapModule

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from .context import RuntimeBootstrapContext, require_initialized
from .exports import CapabilityExportsModule, RuntimeExportsModule, build_capability_exports
from .control_plane import ControlPlaneModule
from .lifecycle import LifecycleModule
from .maintenance import OtherDependenciesModule, RuntimeOperationalGCScheduleRegistrationModule
from .runtime_tools import RuntimeFirstPartyToolsModule
from ..personal_tasks.lifecycle import PersonalTasksModule
from .personal_tasks import PersonalTaskRemindersModule
from .attention_watches import AttentionWatchesModule
from .persona_reflection import PersonaReflectionModule, forget_persona_and_task_derivatives
from .schedule_readiness import schedule_target_ready

from ..awareness.source_forgetting import forget_source_evidence, source_evidence_revisions
from ..core.logger import get_logger

from ..agent.execution.function_calling.headless_factory import (
    build_function_calling_orchestrator,
    build_headless_agent_run_request,
)
from ..agent.lifecycle import AgentRuntimeModule, AgentScheduleRegistrationModule
from ..chat import get_chat_read_service
from ..chat.task_agent.factory import create_chat_agent_factory
from ..chat.task_agent.previous_exchange import verified_transcript
from ..memory.chat_turn_links import Row
from ..awareness.lifecycle import (
    SourceModule,
    SourceScheduleRegistrationModule,
    SourceSyncExecutorModule,
)
from ..awareness.scheduler_contrib import request_source_schedule_refresh
from ..channels.lifecycle import ChannelsModule
from ..outreach.lifecycle import OutreachModule
from ..chat.lifecycle import (
    ChatAssistantMemoryProjectionModule,
    ChatDeliveryRecoveryModule,
    ChatForgettingRecoveryModule,
    ChatProjectorModule,
    ChatStoreModule,
    ControlTranscriptSubscriberModule,
)
from ..config import get_config
from ..config.lifecycle import ConfigurationModule
from ..context.lifecycle import ContextModule
from ..core.lifecycle import CoreDependenciesModule, InitializationStateModule
from ..db.lifecycle import DatabaseMigrationModule
from ..events.lifecycle import (
    MessageBusModule,
    PluginIngressProcessorModule,
    RuntimeCommandProcessorModule,
    RuntimeCommandQueueModule,
)
from ..identity.lifecycle import IdentityModule
from ..llm.lifecycle import LLMPoolModule, LLMRuntimeModule, LLMUsageSubscriberModule
from ..location.lifecycle import LocationModule
from ..mcp.lifecycle import MCPModule
from ..memory.lifecycle import (
    L1MaintenanceScheduleRegistrationModule,
    L2DeriveScheduleRegistrationModule,
    L2MaintenanceScheduleRegistrationModule,
    L2ConsolidationScheduleRegistrationModule,
    L3MaintenanceScheduleRegistrationModule,
    L3SummaryScheduleRegistrationModule,
    L4MaintenanceScheduleRegistrationModule,
    MemoryIngestionSubscriberModule,
    MemoryStoreModule,
    MemoryProcessingModule,
)
from ..memory.clear_generation import current_memory_clear_state
from ..memory.manual_entries.lifecycle import ManualEntriesModule
from ..memory.history_imports.lifecycle import HistoryImportsModule
from ..memory.portability.recovery import MemoryRestoreRecoveryModule
from ..media.lifecycle import MediaRegistryModule
from ..personality.lifecycle import PersonalityModule
from .plugin_system import PluginSystemModule, PluginActivationModule
from ..runtime_trace import RuntimeTraceStore
from ..runtime_trace.lifecycle import RuntimeTraceSubscriberModule
from ..scheduler.lifecycle import SchedulerActivationModule, SchedulerModule
from ..hooks.lifecycle import HooksModule
from ..skills.lifecycle import SkillsModule
from ..timeline.handler import build_timeline_handler
from ..timeline.lifecycle import TimelineModule, TimelineOrganizationModule, TimelineSchedulersModule
from .user_projections import configure_user_projection_runtime
from ..tools import tool_registry
from ..tools.lifecycle import ToolsModule
from ..user_profile.portrait_projection_scheduler import (
    schedule_portrait_projection_refresh,
)

logger = get_logger(__name__)


async def _is_global_conversation_clear_pending() -> bool:
    pending_count = await get_chat_read_service().aget_interrupted_global_clear_count()
    return pending_count is not None


RuntimeWorkerPhaseBuilder = Callable[[RuntimeBootstrapContext], list[LifecycleModule]]


@dataclass(frozen=True, slots=True)
class RuntimeWorkerPhaseDefinition:
    """Describes one ordered phase in the runtime-worker startup plan."""

    phase_id: str
    title: str
    description: str
    module_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _RuntimeWorkerPhaseSpec:
    """Private phase spec used to construct modules and public metadata."""

    phase_id: str
    title: str
    description: str
    build_modules: RuntimeWorkerPhaseBuilder


def _build_runtime_trace_module(context: RuntimeBootstrapContext) -> LifecycleModule:
    async def _init_runtime_trace() -> None:
        runtime_paths = context.core.runtime_paths
        if runtime_paths is None:
            raise RuntimeError("runtime paths is not initialized")

        async def read_plugin_ingress_clear_state() -> tuple[int, float]:
            return await current_memory_clear_state(str(runtime_paths.memory_db_path))

        store = RuntimeTraceStore(
            db_path=str(runtime_paths.runtime_trace_db_path),
            plugin_ingress_clear_state_reader=read_plugin_ingress_clear_state,
        )
        context.runtime_trace.store = store
        await store.initialize()

    async def _shutdown_runtime_trace() -> None:
        if context.runtime_trace.store is not None:
            await context.runtime_trace.store.shutdown()
            context.runtime_trace.store = None

    return LifecycleModule(
        name="runtime_trace",
        dependencies=("runtime_database_migrations",),
        init=_init_runtime_trace,
        shutdown=_shutdown_runtime_trace,
    )


def _build_subprocess_orphan_cleanup_module(
    context: RuntimeBootstrapContext,
) -> LifecycleModule:
    """Sweep stale child processes from prior backend runs.

    Must execute before any module that spawns a long-lived subprocess
    (plugins, MCP servers, code-agent CLIs). The PID registry that backs
    this cleanup is populated by `ManagedSubprocess.spawn(...)` from
    `magi_plugin_sdk.subprocess`.
    """

    async def _init_subprocess_cleanup() -> None:
        # Lazy import: SDK is part of our environment but we avoid loading
        # it at module-import time in case the SDK is installed in a venv
        # path that hasn't been finalized yet.
        from magi_plugin_sdk.subprocess import ManagedSubprocess

        try:
            killed = ManagedSubprocess.cleanup_orphans()
            if killed:
                logger.info(
                    "Subprocess orphan cleanup completed",
                    killed=killed,
                )
        except Exception as exc:  # noqa: BLE001
            # Cleanup is best-effort — never block boot on it.
            logger.warning(
                "Subprocess orphan cleanup failed",
                error=repr(exc),
            )

    return LifecycleModule(
        name="subprocess_orphan_cleanup",
        init=_init_subprocess_cleanup,
    )


def _build_infrastructure_modules(context: RuntimeBootstrapContext) -> list[LifecycleModule]:
    """Build the infrastructure-first phase of the runtime worker."""
    return [
        # Must come first — kills any stale children left behind by a
        # previous backend instance (crash, force-quit, kill -9) before
        # plugin / MCP / agent modules start spawning new ones.
        _build_subprocess_orphan_cleanup_module(context),
        CoreDependenciesModule(context),
        InitializationStateModule(context),
        StoragePluginBootstrapModule(context),
        # A kill between restore file swaps and runtime validation leaves a
        # durable journal. Resolve it before Alembic opens either memory DB.
        MemoryRestoreRecoveryModule(context),
        # Apply Alembic schema migrations before any store opens a connection.
        # Owned by the db package (db/lifecycle.py); depends on core deps for
        # runtime paths + initialized db files. Splitting this out of
        # CoreDependenciesModule removes the core -> db import cycle.
        DatabaseMigrationModule(context),
        PersonalTasksModule(context),
        # L1 substrate — identity must initialize right after core so
        # runtime_paths.identity_db_path is available. Channels/api/
        # awareness modules later in the lifecycle pull the resolver
        # off the bootstrap context (no hard dependency edge — identity
        # is L1, everything imports down to it).
        IdentityModule(context),
        ConfigurationModule(context),
        StructuredStorageModule(context),
        CapabilityExportsModule(
            "runtime_chat_storage_exports",
            dependencies=("runtime_structured_storage",),
            bindings=lambda: {
                "chat_store": context.chat.store,
                "chat_read_service": context.chat.reader,
            },
        ),
        RuntimeCommandQueueModule(context),
        MessageBusModule(context),
        ChatStoreModule(context),
        PluginSystemModule(
            context,
            tool_registry=tool_registry,
            request_source_schedule_refresh=request_source_schedule_refresh,
        ),
        LLMPoolModule(context),
        LLMRuntimeModule(context),
    ]


def _build_stateful_service_modules(context: RuntimeBootstrapContext) -> list[LifecycleModule]:
    """Build the stateful services and shared runtime stores phase."""
    async def verify_exchange(persona_id: str, user: Row, reply: Row) -> bool:
        store = require_initialized(context.chat.store, "chat store")
        return await verified_transcript(store, persona_id, user, reply)

    return [
        MemoryStoreModule(
            context,
            portrait_projection_refresh_registrar=lambda memory: configure_user_projection_runtime(context, memory),
            external_source_revisions=lambda ids: source_evidence_revisions(context.plugins.source_store, ids),
            external_source_cleanup=lambda ids, keys: forget_source_evidence(context.plugins.source_store, ids, keys),
            external_derivation_cleanup=lambda event_ids: forget_persona_and_task_derivatives(context, event_ids),
        ),
        MemoryProcessingModule(context),
        PluginActivationModule(context),
        ChatForgettingRecoveryModule(context),
        MediaRegistryModule(context),  # after memory store so unified_memory.l1 exists
        LocationModule(
            context,
            proxy_url_resolver=lambda: get_config().network.proxy_url(),
        ),  # owns location pipeline; reads memory.db path directly
        ManualEntriesModule(context),  # owns manual-entry store/asset/weather construction
        HistoryImportsModule(context),  # owns one-shot preview/import continuation
        MemoryIngestionSubscriberModule(context),
        LLMUsageSubscriberModule(context),
        ChatProjectorModule(context),
        ChatAssistantMemoryProjectionModule(context),
        ControlTranscriptSubscriberModule(context),
        _build_runtime_trace_module(context),
        RuntimeTraceSubscriberModule(context),
        HooksModule(context),
        # Host-register first-party runtime tools (e.g. the sub-agent-spawning
        # `agent` tool, which lives at L12 in magi.agent.runtime_tools and so
        # cannot be registered by the L8 core-tools plugin). Declared before
        # ToolsModule and depended on by it, so the `agent` tool is present in
        # the registry by the time ToolsModule configures it.
        RuntimeFirstPartyToolsModule(context),
        ToolsModule(context),
        SkillsModule(
            context,
            tool_registry=tool_registry,
            orchestrator_factory=build_function_calling_orchestrator,
            agent_run_request_factory=build_headless_agent_run_request,
        ),
        MCPModule(context),
        PersonalityModule(context),
        SourceModule(context),
        ContextModule(context),
        AgentRuntimeModule(
            context,
            create_chat_agent_factory=create_chat_agent_factory,
            verify_exchange=verify_exchange,
            chat_read_service_factory=get_chat_read_service,
            build_timeline_handler=build_timeline_handler,
            global_clear_pending=_is_global_conversation_clear_pending,
        ),
    ]


def _build_processing_modules(context: RuntimeBootstrapContext) -> list[LifecycleModule]:
    """Build long-running processors and business-facing background services."""
    return [
        ChatDeliveryRecoveryModule(context),
        RuntimeCommandProcessorModule(context),
        PluginIngressProcessorModule(
            context,
            global_clear_pending=_is_global_conversation_clear_pending,
        ),
        TimelineModule(context),
        SchedulerModule(context, target_ready=lambda target: schedule_target_ready(context, target)),
        AgentScheduleRegistrationModule(context),
        SourceScheduleRegistrationModule(context),
    ]


def _build_exports_and_maintenance_modules(
    context: RuntimeBootstrapContext,
) -> list[LifecycleModule]:
    """Build exports, schedule registration, and remaining maintenance modules."""
    return [
        *build_capability_exports(context),
        RuntimeExportsModule(context),
        ControlPlaneModule(context),
        L1MaintenanceScheduleRegistrationModule(context),
        L2MaintenanceScheduleRegistrationModule(context),
        L2ConsolidationScheduleRegistrationModule(context),
        L2DeriveScheduleRegistrationModule(
            context,
            portrait_refresh_scheduler=schedule_portrait_projection_refresh,
        ),
        L3SummaryScheduleRegistrationModule(context),
        L3MaintenanceScheduleRegistrationModule(context),
        L4MaintenanceScheduleRegistrationModule(context),
        TimelineOrganizationModule(context),
        TimelineSchedulersModule(context),
        RuntimeOperationalGCScheduleRegistrationModule(context),
        OtherDependenciesModule(context),
        ChannelsModule(context, synthesize=synthesize_delivery),
        OutreachModule(context),
        PersonalTaskRemindersModule(context),
        PersonaReflectionModule(context),
        AttentionWatchesModule(context),
        SchedulerActivationModule(context),
        SourceSyncExecutorModule(context),
    ]


_RUNTIME_WORKER_PHASE_SPECS: tuple[_RuntimeWorkerPhaseSpec, ...] = (
    _RuntimeWorkerPhaseSpec(
        phase_id="infrastructure",
        title="Infrastructure Bring-up",
        description="Core runtime dependencies, configuration, persistence primitives, plugin metadata, and the lazy LLM pool.",
        build_modules=_build_infrastructure_modules,
    ),
    _RuntimeWorkerPhaseSpec(
        phase_id="stateful_services",
        title="Stateful Services",
        description="Shared stores, tool/skill runtime, personality state, sources, context assembly, and agent runtime objects.",
        build_modules=_build_stateful_service_modules,
    ),
    _RuntimeWorkerPhaseSpec(
        phase_id="processing",
        title="Processors And Services",
        description="Long-running processors, timeline orchestration, scheduler services, and source execution loops.",
        build_modules=_build_processing_modules,
    ),
    _RuntimeWorkerPhaseSpec(
        phase_id="exports_and_maintenance",
        title="Exports And Maintenance",
        description="DI exports, maintenance schedule registration, remaining dependencies, and external channel bindings.",
        build_modules=_build_exports_and_maintenance_modules,
    ),
)


def _build_runtime_worker_phase_entries(
    context: RuntimeBootstrapContext,
) -> tuple[tuple[_RuntimeWorkerPhaseSpec, list[LifecycleModule]], ...]:
    """Build modules grouped by ordered runtime-worker phase."""
    return tuple((spec, spec.build_modules(context)) for spec in _RUNTIME_WORKER_PHASE_SPECS)


@lru_cache(maxsize=1)
def get_runtime_worker_phase_definitions() -> tuple[RuntimeWorkerPhaseDefinition, ...]:
    """Return ordered runtime-worker phase metadata with concrete module names."""
    context = RuntimeBootstrapContext()
    return tuple(
        RuntimeWorkerPhaseDefinition(
            phase_id=spec.phase_id,
            title=spec.title,
            description=spec.description,
            module_names=tuple(module.name for module in modules),
        )
        for spec, modules in _build_runtime_worker_phase_entries(context)
    )


@lru_cache(maxsize=1)
def get_runtime_worker_module_order() -> tuple[str, ...]:
    """Return the flattened runtime-worker startup module order."""
    return tuple(
        module_name
        for phase in get_runtime_worker_phase_definitions()
        for module_name in phase.module_names
    )


@lru_cache(maxsize=1)
def describe_runtime_worker_phase_plan() -> str:
    """Return a human-readable summary of the runtime-worker startup phases."""
    return " | ".join(
        f"{phase.phase_id}={','.join(phase.module_names)}"
        for phase in get_runtime_worker_phase_definitions()
    )


def build_runtime_worker_modules(context: RuntimeBootstrapContext) -> list[LifecycleModule]:
    """Build lifecycle modules required by the background runtime worker.

    Dependencies determine startup order; phases group ownership for documentation.
    """
    modules = [module for _, group in _build_runtime_worker_phase_entries(context) for module in group]
    # Only the management substrate is process-critical. Optional capabilities
    # own their failures and block their dependents rather than repair APIs.
    critical = {
        "runtime_core_dependencies", "runtime_initialization_state", "runtime_memory_restore_recovery",
        "runtime_storage_plugins", "runtime_database_migrations", "runtime_configuration", "runtime_structured_storage", "runtime_command_queue",
        "runtime_chat_storage_exports", "runtime_chat_store", "runtime_message_bus", "runtime_chat_projector", "runtime_trace",
        "runtime_control_plane", "runtime_base_exports",
    }
    for module in modules:
        module.critical = module.name in critical
    return modules



__all__ = [
    "RuntimeWorkerPhaseDefinition",
    "build_runtime_worker_modules",
    "describe_runtime_worker_phase_plan",
    "get_runtime_worker_module_order",
    "get_runtime_worker_phase_definitions",
]
