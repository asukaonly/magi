"""Foreground controls for the originating owner's durable batch."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk import ParameterType, Tool, ToolParameter, ToolResult, ToolSchema

from magi.core.tool_context import ToolExecutionContext

from ..contracts import BatchJobStatus
from ..store import default_batch_store
from ._runtime import concurrency_report, owned_job, resolve_driver, unavailable, wake_job


class BatchControlTool(Tool):
    """List pending decisions, fence a whole job or explicitly resume its queued work."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="batch_control", category="automation", dangerous=True,
            description=(
                "Check an existing batch or pause/resume the whole job at the user's request. "
                "Status separates requested and effective concurrency from active runs and lists versioned review items. Pause stops new claims and asks active tasks to stop. "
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
                return unavailable()
            await driver.pause(job.job_id)
        elif action == "resume":
            driver = resolve_driver(self, store)
            if driver is None:
                return unavailable()
            if await store.set_paused(job.job_id, paused=False):
                return await wake_job(driver, store, job.job_id)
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
            "model_calls": current.llm_calls, "model_call_limit": current.max_llm_calls,
            **concurrency_report(current),
            "active_runs": len(await store.lease_owners(job.job_id)),
            "review_items": [
                {"item_id": item.item_id, "review_version": item.updated_at_ms,
                 "input": item.input, "result": item.result, "reason": item.review_reason}
                for item in items[:20]
            ],
            "next_after": items[19].item_id if len(items) > 20 else None,
        })
