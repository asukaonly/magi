"""Bootstrap wiring for the background-task runtime.

This helper composes the persistence store, manager, launch
service, and retention schedule contributor into a single bundle that
:mod:`magi.agent.lifecycle` wires into ``AgentRuntimeModule``. Keeping the
plumbing here means the lifecycle module stays a thin assembly site.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Any, Callable

from magi.config.models import BackgroundTasksSettings, LLMScenario

from ..agent.background import (
    BackgroundLaunchService,
    BackgroundTaskManager,
    BackgroundTaskRetentionScheduleContrib,
    BackgroundTaskStore,
    build_background_run_fn,
)
from ..agent.background.contracts import BackgroundTask
from ..agent.batch.contracts import BatchRunIdentity
from ..agent.batch.store import default_batch_store
from ..agent.execution.task_budget import TaskExecutionBudgetStore
from ..agent.execution.function_calling import FunctionCallingOrchestrator
from ..agent.scheduled_agent_task import ScheduleReader, verify_scheduled_scope
from ..tools.registry import tool_registry


@dataclass(slots=True)
class BackgroundTaskWiring:
    """Runtime-owned background-task components.

    The launch service is shared by every chat agent instance. The manager
    owns concurrency state and the persistence store.
    """

    store: BackgroundTaskStore
    manager: BackgroundTaskManager
    launch_service: BackgroundLaunchService
    retention_schedule: BackgroundTaskRetentionScheduleContrib


def _batch_budget(task: BackgroundTask) -> TaskExecutionBudgetStore:
    identity = BatchRunIdentity.from_trigger(task.spec.trigger)
    if identity is None or identity.lease_owner != task.task_id:
        raise PermissionError("Missing batch budget authority")
    return default_batch_store().lease_budget(identity)


def build_background_task_wiring(
    *,
    store_db_path: str,
    llm_adapter: Any,
    llm_pool: Any,
    skill_runner: Any,
    runtime_trace_store: Any,
    chat_task_budget_store: Any,
    run_plan_store: Any,
    read_schedule: ScheduleReader,
    settings: BackgroundTasksSettings,
    permission_gateway_provider: Callable[[], Any] | None = None,
) -> BackgroundTaskWiring:
    """Construct the background-task components in their dependency order.

    The returned orchestrator-backed ``run_fn`` is fresh for this
    runtime and is *not* bound to any chat agent's callbacks, giving
    background runs their own runtime-trace identity as the design
    doc requires.
    """
    store = BackgroundTaskStore(db_path=store_db_path)
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=tool_registry,
        llm_adapter=llm_adapter,
        active_model_provider=lambda: llm_pool.resolve(LLMScenario.CORE),
        skill_runner=skill_runner,
        runtime_trace_store=runtime_trace_store,
        scenario_llm_pool=llm_pool,
        permission_gateway_provider=permission_gateway_provider,
    )
    run_fn = build_background_run_fn(
        function_calling_orchestrator=orchestrator,
        chat_task_budget_store=chat_task_budget_store,
        background_task_budget_store=store,
        batch_budget_provider=_batch_budget,
        run_plan_store=run_plan_store,
    )
    manager = BackgroundTaskManager(
        store=store,
        run_fn=run_fn,
        settings=settings,
    )
    manager.register_trigger_guard("scheduled", partial(verify_scheduled_scope, read_schedule=read_schedule))
    launch_service = BackgroundLaunchService(manager=manager)
    retention_schedule = BackgroundTaskRetentionScheduleContrib(
        store=store,
    )
    return BackgroundTaskWiring(
        store=store,
        manager=manager,
        launch_service=launch_service,
        retention_schedule=retention_schedule,
    )


__all__ = [
    "BackgroundTaskWiring",
    "build_background_task_wiring",
]
