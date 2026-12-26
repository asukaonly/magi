"""Agent tool: write item outcomes back to the batch manifest (array)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from magi.core.tool_context import ToolExecutionContext

from ..contracts import ItemOutcome
from ..store import default_batch_store

# agent.batch.tools is host runtime-control code (L12). Import the Tool base +
# schema helpers straight from the SDK (downward, legal), mirroring how
# magi.agent.runtime_tools.agent_tool imports its contracts.
from magi_plugin_sdk import (
    Tool,
    ToolErrorCode,
    ToolResult,
    ToolSchema,
)


class _Report(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str = Field(min_length=1)
    updates: list[ItemOutcome] = Field(min_length=1)


class BatchItemUpdateTool(Tool):
    """Apply a batch of item outcomes. Only items currently 'running' change."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="batch_item_update",
            description=(
                "Write outcomes for one or more batch items back to the manifest. "
                "Call incrementally as you finish items. Each update needs item_id + "
                "status (done|failed|needs_review|skipped), optional result object, "
                "review_reason, error. All items must belong to this run."
            ),
            category="automation", effect_class="local_write", effect_replay_policy="reconcilable",
            input_schema=_Report.model_json_schema(),
        )

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        try:
            _Report.model_validate(parameters)
        except ValidationError:
            return False, "Use the declared update fields, status and result object"
        return True, None

    async def execute(self, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
        try:
            report = _Report.model_validate(parameters)
        except ValidationError:
            return ToolResult(
                success=False, error="Use the declared update fields, status and result object",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        job_id = report.job_id
        store = default_batch_store()
        job = await store.get_job(job_id)
        if (
            job is None or not context.task_id or context.execution_preset != "batch"
            or context.caller_user_id != job.owner
            or context.caller_session_id != job.origin_session_id
        ):
            return ToolResult(success=False, error="Batch owner mismatch", error_code="PERMISSION_DENIED")
        applied = await store.update_items(job_id, report.updates, lease_owner=context.task_id)
        if not applied:
            return ToolResult(
                success=False, error="The batch lease or item status changed", error_code="STALE_BATCH_LEASE",
                metadata={"effect_state": "none"},
            )
        return ToolResult(success=True, data={"applied": applied})
