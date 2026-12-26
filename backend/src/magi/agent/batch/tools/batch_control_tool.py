"""Foreground controls for the originating owner's durable batch."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk import ParameterType, Tool, ToolExecutionContext, ToolParameter, ToolResult, ToolSchema

from ...background.provider import get_optional_background_task_manager
from ..contracts import BatchJob, BatchJobStatus
from ..driver import BatchDriver
from ..store import BatchStore, default_batch_store


async def owned_job(store: BatchStore, job_id: str, context: ToolExecutionContext) -> BatchJob | None:
    """Do not expose review evidence or decisions across conversations or to workers."""
    if not job_id or context.task_id or context.env_vars.get("execution_preset", "chat") != "chat":
        return None
    job = await store.get_job(job_id)
    if (
        job and job.owner == context.env_vars.get("user_id")
        and job.origin_session_id == context.env_vars.get("session_id")
    ):
        return job
    return None


def resolve_driver(tool: Tool, store: BatchStore) -> BatchDriver | None:
    manager = get_optional_background_task_manager()
    if manager is None or not manager.accepting_work:
        return None
    return BatchDriver(manager, tool_registry=tool._tool_registry_ref, store_factory=lambda: store)


async def wake_job(tool: Tool, store: BatchStore, job_id: str) -> dict[str, Any]:
    """RUNNING is the durable wake if this process cannot enqueue immediately."""
    job = await store.get_job(job_id)
    if job is None or job.status is not BatchJobStatus.RUNNING:
        return {"status": job.status.value if job else "missing"}
    driver = resolve_driver(tool, store)
    if driver is None:
        return {"status": job.status.value, "dispatch": "pending"}
    try:
        started = await driver.kickoff(job_id)
    except Exception as exc:
        job = await store.get_job(job_id)
        return {"status": job.status.value if job else "missing", "dispatch": "failed", "error": type(exc).__name__}
    job = await store.get_job(job_id)
    return {"status": job.status.value if job else "missing", "started": started}


class BatchControlTool(Tool):
    """List pending decisions, fence a whole job or explicitly resume its queued work."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="batch_control", category="automation", dangerous=True,
            description=(
                "Check an existing batch or pause/resume the whole job at the user's request. "
                "Status lists versioned review items. Pause stops new claims and asks active tasks to stop. "
                "Resume restarts pending work. Unconfirmed items still require batch_review."
            ),
            effect_class="local_write", effect_replay_policy="idempotent",
            metadata={"read_only_actions": ["status"]},
            parameters=[
                ToolParameter(name="job_id", type=ParameterType.STRING, required=True, description="Batch ID"),
                ToolParameter(name="action", type=ParameterType.STRING, required=True,
                              enum=["status", "pause", "resume"], description="Requested job action"),
                ToolParameter(name="after", type=ParameterType.STRING, required=False,
                              description="Use next_after from the previous status page"),
            ],
        )

    async def execute(self, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
        store = default_batch_store()
        job = await owned_job(store, parameters.get("job_id", ""), context)
        if job is None:
            return ToolResult(success=False, error="Batch unavailable", error_code="PERMISSION_DENIED")
        action = parameters.get("action")
        if action == "pause":
            driver = resolve_driver(self, store)
            if driver is None:
                return ToolResult(success=False, error="Background service unavailable", error_code="UNAVAILABLE")
            await driver.pause(job.job_id)
        elif action == "resume":
            if await store.set_paused(job.job_id, paused=False):
                return ToolResult(success=True, data=await wake_job(self, store, job.job_id))
            current = await store.get_job(job.job_id)
            if current and current.status is BatchJobStatus.PAUSED:
                return ToolResult(
                    success=False, error="The batch is still draining", error_code="BATCH_DRAINING",
                    metadata={"effect_state": "none"},
                )
        elif action != "status":
            return ToolResult(success=False, error="Invalid batch action", error_code="INVALID_PARAMETERS")
        current = await store.get_job(job.job_id)
        if current is None:
            return ToolResult(success=False, error="Batch unavailable", error_code="NOT_FOUND")
        items = await store.review_page(job.job_id, after=parameters.get("after") or "", limit=21)
        return ToolResult(success=True, data={
            "job_id": job.job_id, "status": current.status.value, "counts": await store.status_counts(job.job_id),
            "active_runs": len(await store.lease_owners(job.job_id)),
            "review_items": [
                {"item_id": item.item_id, "review_version": item.updated_at_ms,
                 "input": item.input, "reason": item.review_reason}
                for item in items[:20]
            ],
            "next_after": items[19].item_id if len(items) > 20 else None,
        })
