"""BatchDriver — production wiring: drive batch jobs via the real BackgroundManager.

Binds the runner's enqueue and completion operations to
real bounded background agent runs. ``on_terminal`` is registered as a
``BackgroundTaskManager`` terminal listener at bootstrap; ``kickoff`` is called by
``batch_create`` to fire the first batch. task-agnostic — it only reads
``job.handler_ref`` / ``job.handler_config`` and the opaque item inputs.

The manager is injected (not imported) so this stays unit-testable with a fake.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
import asyncio
from pathlib import Path
from typing import Any

from magi_plugin_sdk.run_trigger import RunTrigger

from ..background import (
    BackgroundTask, BackgroundTaskAdmissionBlockedError, BackgroundTaskSpec, BackgroundTaskTriggerSource,
)
from ..background.contracts import BackgroundTaskStatus
from .contracts import BatchJob, BatchJobStatus, BatchRunIdentity
from .runner import (
    build_batch_goal,
    replenish_job,
)
from .store import default_batch_store
from .tool_selection import (
    BatchToolRegistry,
    BatchToolSelectionError,
    resolve_batch_tool_names,
)

logger = logging.getLogger(__name__)


def _valid_workspace(root: str) -> bool:
    path = Path(root)
    return path.is_dir() and str(path.resolve()) == root


class BatchDriver:
    """Wraps the runtime BackgroundTaskManager to drive manifest batch jobs."""

    def __init__(
        self,
        manager: Any,
        *,
        tool_registry: BatchToolRegistry,
        store_factory: Any = default_batch_store,
    ) -> None:
        self._manager = manager
        self._tool_registry = tool_registry
        self._store_factory = store_factory

    async def _enqueue_run(self, job: Any, items: Any, *, tools: list[str]) -> None:
        prompt = job.handler_config.get("prompt") or f"Use skill '{job.handler_ref}' to process each item."
        spec = BackgroundTaskSpec(
            user_id=job.owner,
            session_id=job.origin_session_id,
            origin_turn_id=job.origin_turn_id,
            title=f"[batch:{job.job_id}] {job.title}",
            goal=build_batch_goal(prompt, job, items),
            selected_tools=tools,
            execution_preset="batch",
            workspace_path=job.seed_spec.get("root"),
            allow_memory_lookup=False,
            trigger_source=BackgroundTaskTriggerSource.RULE,
            trigger=RunTrigger(
                trigger_type="batch",
                source_channel="batch",
                requester=job.owner,
                priority="background",
                correlation=[job.job_id],
                payload={"lease_owner": items[0].lease_owner},
            ),
        )
        owner = items[0].lease_owner
        try:
            await self._manager.enqueue(spec, task_id=owner)
        except (Exception, asyncio.CancelledError):
            # A queue wake can fail after durable admission. Only release a missing task.
            if await self._manager.get_task(owner) is None:
                await self._store_factory().settle_lease(job.job_id, owner, orphaned=True)
            raise

    async def _admit_job(self, store: Any, job: Any) -> list[str]:
        try:
            return resolve_batch_tool_names(
                job.handler_config.get("tools"),
                registry=self._tool_registry,
            )
        except BatchToolSelectionError as exc:
            await store.set_job_status(job.job_id, BatchJobStatus.FAILED)
            logger.error(
                "Batch job rejected because its tool selection is unavailable | "
                "job_id=%s | error=%s",
                job.job_id,
                exc,
            )
            raise

    def _enqueue_admitted(
        self,
        tools: list[str],
    ) -> Callable[[Any, Any], Awaitable[None]]:
        async def enqueue(job: Any, items: Any) -> None:
            await self._enqueue_run(job, items, tools=tools)

        return enqueue

    def _effective_n(self, job: Any) -> int:
        """Batch's in-flight cap: honor job.concurrency, never exceed the global
        pool minus one reserved slot, but always allow at least 1."""
        return max(1, min(job.concurrency, self._manager.max_concurrent - 1))

    def attach(self) -> None:
        """Install the single lease authority before pending tasks can resume."""
        self._manager.register_trigger_guard("batch", self.verify_lease)
        self._manager.add_listener(self.on_terminal)

    @staticmethod
    def _owns(task: BackgroundTask, job: BatchJob, identity: BatchRunIdentity) -> bool:
        return (
            task.task_id == identity.lease_owner
            and identity.job_id == job.job_id
            and task.spec.user_id == job.owner
            and task.spec.session_id == job.origin_session_id
            and task.spec.origin_turn_id == job.origin_turn_id
            and task.spec.workspace_path == job.seed_spec.get("root")
        )

    async def verify_lease(self, task: BackgroundTask) -> None:
        """Do not let pending, superseded, paused or cross-scope tasks execute."""
        identity = BatchRunIdentity.from_trigger(task.spec.trigger)
        store = self._store_factory()
        job = await store.get_job(identity.job_id) if identity else None
        root = task.spec.workspace_path
        if root and not await asyncio.to_thread(_valid_workspace, root):
            raise PermissionError("Batch workspace has changed")
        if (
            not job or not identity or not self._owns(task, job, identity)
            or job.status is not BatchJobStatus.RUNNING
            or task.task_id not in await store.lease_owners(job.job_id)
        ):
            raise PermissionError("Batch lease is no longer active")

    async def kickoff(self, job_id: str) -> int:
        """Drive a durable running job, including an empty manifest awaiting closure."""
        store = self._store_factory()
        job = await store.get_job(job_id)
        if job is None or job.status is not BatchJobStatus.RUNNING:
            return 0
        if not self._manager.accepting_work:
            raise BackgroundTaskAdmissionBlockedError("Background service unavailable")
        tools = await self._admit_job(store, job)
        return await replenish_job(
            store, job, enqueue_run=self._enqueue_admitted(tools), target_n=self._effective_n(job),
        )

    async def resume_running_jobs(self) -> int:
        """Reattach live claims and settle missed terminal events before replenishment."""
        store = self._store_factory()
        resumed = 0
        jobs = await store.list_jobs_by_status(BatchJobStatus.PAUSED)
        jobs.extend(await store.list_jobs_by_status(BatchJobStatus.RUNNING))
        for job in jobs:
            for owner in await store.lease_owners(job.job_id):
                task = await self._manager.get_task(owner)
                if task is None:
                    await store.settle_lease(job.job_id, owner, orphaned=True)
                    continue
                identity = BatchRunIdentity.from_trigger(task.spec.trigger)
                if identity is None or not self._owns(task, job, identity):
                    await store.settle_lease(job.job_id, owner, cancelled=True)
                elif task.status in BackgroundTaskStatus.terminal():
                    await store.settle_lease(
                        job.job_id, owner, cancelled=task.status is BackgroundTaskStatus.CANCELLED,
                    )
            if job.status is BatchJobStatus.PAUSED or not self._manager.accepting_work:
                await self.pause(job.job_id)
                continue
            try:
                await self.kickoff(job.job_id)
            except BatchToolSelectionError:
                continue
            resumed += 1
        return resumed

    async def pause(self, job_id: str) -> bool:
        """Stop admission before sending cooperative cancellation to this job's owners."""
        store = self._store_factory()
        changed = await store.set_paused(job_id, paused=True)
        job = await store.get_job(job_id)
        if job is None or job.status is not BatchJobStatus.PAUSED:
            return False
        for owner in await store.lease_owners(job_id):
            task = await self._manager.get_task(owner)
            if task is None:
                await store.settle_lease(job_id, owner, orphaned=True)
                continue
            identity = BatchRunIdentity.from_trigger(task.spec.trigger)
            if not identity or not self._owns(task, job, identity) or task.status.is_terminal:
                await store.settle_lease(job_id, owner, cancelled=True)
            else:
                await self._manager.cancel(owner, reason="batch_paused")
        return changed

    async def on_terminal(self, task: BackgroundTask) -> None:
        """One terminal callback releases one lease. User stops require review."""
        identity = BatchRunIdentity.from_trigger(task.spec.trigger)
        if identity is None or task.status not in BackgroundTaskStatus.terminal():
            return
        store = self._store_factory()
        job = await store.get_job(identity.job_id)
        if job is None or not self._owns(task, job, identity):
            return
        settled = await store.settle_lease(
            job.job_id, identity.lease_owner, cancelled=task.status is BackgroundTaskStatus.CANCELLED,
        )
        if settled and self._manager.accepting_work:
            await self.kickoff(job.job_id)
