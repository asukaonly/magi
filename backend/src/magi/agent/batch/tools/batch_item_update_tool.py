"""Agent tool: write item outcomes back to the batch manifest (array)."""
from __future__ import annotations

from typing import Any, Dict

from magi.core.tool_context import ToolExecutionContext

from .. import BatchItemStatus, ItemOutcome
from ..store import default_batch_store

# agent.batch.tools is host runtime-control code (L12). Import the Tool base +
# schema helpers straight from the SDK (downward, legal), mirroring how
# magi.agent.runtime_tools.agent_tool imports its contracts.
from magi_plugin_sdk import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolParameter,
    ToolResult,
    ToolSchema,
)


class BatchItemUpdateTool(Tool):
    """Apply a batch of item outcomes. Only items currently 'running' change."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="batch_item_update",
            description=(
                "Write outcomes for one or more batch items back to the manifest. "
                "Call incrementally as you finish items. Each update needs item_id + "
                "status (done|failed|needs_review|skipped); optional result, "
                "review_reason, error. All items must belong to this run."
            ),
            category="automation", effect_class="local_write", effect_replay_policy="reconcilable",
            parameters=[
                ToolParameter(
                    name="job_id", type=ParameterType.STRING, required=True,
                    description="The batch job id.",
                ),
                ToolParameter(
                    name="updates", type=ParameterType.ARRAY, required=True,
                    array_item_type=ParameterType.OBJECT,
                    description="List of {item_id, status, result?, review_reason?, error?}.",
                ),
            ],
        )

    async def execute(
        self, parameters: Dict[str, Any], context: ToolExecutionContext
    ) -> ToolResult:
        job_id = parameters.get("job_id")
        raw = parameters.get("updates") or []
        if not isinstance(job_id, str) or not job_id or not isinstance(raw, list) or not raw:
            return ToolResult(
                success=False, error="job_id and updates[] are required",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        try:
            outcomes = [
                ItemOutcome(
                    item_id=u["item_id"],
                    status=BatchItemStatus(u["status"]),
                    result=u.get("result"),
                    review_reason=u.get("review_reason"),
                    error=u.get("error"),
                )
                for u in raw
            ]
        except (KeyError, ValueError, TypeError) as exc:
            return ToolResult(
                success=False, error=f"bad update entry: {exc}",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )

        for outcome in outcomes:
            result = outcome.result
            if isinstance(result, dict) and "dedup_key" in result and (
                not isinstance(result["dedup_key"], str) or not result["dedup_key"].strip()
            ):
                return ToolResult(
                    success=False, error="A deduplication key must be a non-empty string",
                    error_code=ToolErrorCode.INVALID_PARAMETERS.value,
                )
        store = default_batch_store()
        job = await store.get_job(job_id)
        if (
            job is None or not context.task_id or context.execution_preset != "batch"
            or context.caller_user_id != job.owner
            or context.caller_session_id != job.origin_session_id
            or any(not isinstance(oc.item_id, str) or not oc.item_id for oc in outcomes)
        ):
            return ToolResult(success=False, error="Batch owner mismatch", error_code="PERMISSION_DENIED")
        applied = await store.update_items(job_id, outcomes, lease_owner=context.task_id)
        if not applied:
            return ToolResult(
                success=False, error="The batch lease or item status changed", error_code="STALE_BATCH_LEASE",
                metadata={"effect_state": "none"},
            )
        return ToolResult(success=True, data={"applied": applied})
