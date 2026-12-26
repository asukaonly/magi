"""Agent tool: apply a human review decision to a needs_review item."""
from __future__ import annotations

from typing import Any, Dict

from magi.core.tool_context import ToolExecutionContext

from ..store import default_batch_store
from ._runtime import owned_job, resolve_driver, unavailable, wake_job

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

_DECISIONS = ["approve", "override", "skip"]


class BatchReviewTool(Tool):
    """Resolve a needs_review item: approve/override -> pending; skip -> skipped."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="batch_review",
            description=(
                "Apply a review decision to a needs_review batch item. "
                "approve/override -> item returns to pending (re-processed, decision "
                "recorded). Skip marks an item skipped. Get review_version from batch_control status first."
            ),
            category="automation", dangerous=True, effect_class="local_write", effect_replay_policy="reconcilable",
            parameters=[
                ToolParameter(
                    name="job_id", type=ParameterType.STRING, required=True,
                    description="The batch job id.",
                ),
                ToolParameter(
                    name="item_id", type=ParameterType.STRING, required=True,
                    description="The item to resolve.",
                ),
                ToolParameter(
                    name="review_version", type=ParameterType.INTEGER, required=True,
                    description="The version of the item that the user reviewed.",
                ),
                ToolParameter(
                    name="decision", type=ParameterType.STRING, required=True,
                    enum=_DECISIONS, description="approve | override | skip.",
                ),
                ToolParameter(
                    name="data", type=ParameterType.OBJECT, required=False,
                    description="Optional override payload (e.g. a corrected name).",
                ),
            ],
        )

    async def execute(
        self, parameters: Dict[str, Any], context: ToolExecutionContext
    ) -> ToolResult:
        decision = parameters.get("decision")
        if decision not in _DECISIONS:
            return ToolResult(
                success=False, error=f"decision must be one of {_DECISIONS}",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        store = default_batch_store()
        job = await owned_job(store, parameters.get("job_id", ""), context)
        if job is None:
            return ToolResult(success=False, error="Batch unavailable", error_code="PERMISSION_DENIED")
        version = parameters.get("review_version")
        if type(version) is not int or not parameters.get("item_id") or (
            decision == "override" and not isinstance(parameters.get("data"), dict)
        ):
            return ToolResult(success=False, error="Invalid review inputs", error_code="INVALID_PARAMETERS")
        driver = resolve_driver(self, store)
        if driver is None:
            return unavailable()
        applied = await store.apply_review(
            job.job_id, parameters["item_id"], decision, review_version=version, data=parameters.get("data"),
        )
        if not applied:
            return ToolResult(
                success=False, error="Review already resolved or superseded. Refresh batch_control status.",
                error_code="STALE_BATCH_REVIEW", metadata={"effect_state": "none"},
            )
        return await wake_job(driver, store, job.job_id, applied=True)
