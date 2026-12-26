"""Bind scheduled target execution to its owning runtime capability."""

from ..core.container import get_container
from .context import RuntimeBootstrapContext
from ..scheduler.contracts import ScheduledTargetType

_TARGET_MODULES = {
    ScheduledTargetType.SOURCE_SYNC: "runtime_source_sync_executor",
    ScheduledTargetType.MEMORY_L1_MAINTENANCE: "runtime_l1_maintenance_scheduler",
    ScheduledTargetType.MEMORY_L2_MAINTENANCE: "runtime_l2_maintenance_scheduler",
    ScheduledTargetType.MEMORY_L2_CONSOLIDATE: "runtime_l2_consolidation_scheduler",
    ScheduledTargetType.MEMORY_L2_DERIVE: "runtime_l2_derive_scheduler",
    ScheduledTargetType.MEMORY_L3_SUMMARY: "runtime_l3_summary_scheduler",
    ScheduledTargetType.MEMORY_L3_MAINTENANCE: "runtime_l3_maintenance_scheduler",
    ScheduledTargetType.MEMORY_L4_MAINTENANCE: "runtime_l4_maintenance_scheduler",
    ScheduledTargetType.USER_AGENT_TASK: "runtime_agent_schedule_registration",
    ScheduledTargetType.PERSONA_REFLECTION: "runtime_persona_reflection",
    ScheduledTargetType.ATTENTION_WATCH: "runtime_attention_watches",
    ScheduledTargetType.PERSONAL_TASK_REMINDER: "runtime_personal_task_reminders",
    ScheduledTargetType.PERSONAL_TASK_RECONCILE: "runtime_personal_task_reminders",
    ScheduledTargetType.OUTREACH_OUTBOX_DRAIN: "runtime_outreach",
    ScheduledTargetType.RUNTIME_OPERATIONAL_GC: "runtime_operational_gc_scheduler",
    ScheduledTargetType.BACKGROUND_TASK_RETENTION: "runtime_agent_core",
    ScheduledTargetType.TIMELINE_ORGANIZATION: "runtime_timeline_organization",
    **{target: "runtime_timeline_schedulers" for target in (
        ScheduledTargetType.TIMELINE_DIARY_NARRATIVE, ScheduledTargetType.TIMELINE_STANDOUT_RESCORE,
        ScheduledTargetType.TIMELINE_MOOD_AGGREGATE, ScheduledTargetType.TIMELINE_REPRESENTATIVE_ASSET,
        ScheduledTargetType.LOCATION_IPGEO_POLL,
    )},
}


def schedule_target_ready(context: RuntimeBootstrapContext, target: ScheduledTargetType) -> bool:
    """Fail closed until the contributor and its dependency graph are ready."""
    if target is ScheduledTargetType.USER_AGENT_TASK:
        manager = context.agent_runtime.background_task_manager
        if manager is None or not manager.accepting_work:
            return False
    owner = get_container().runtime_orchestrator()
    module = _TARGET_MODULES.get(target)
    return module is not None and hasattr(owner, "is_ready") and owner.is_ready(module)
