"""Agent tool: create a long-running, manifest-driven batch job."""
from __future__ import annotations

import asyncio
from typing import Any, Dict

from magi.core.tool_context import ToolExecutionContext

from .. import BatchJobStatus
from ._runtime import is_foreground, resolve_driver, unavailable, wake_job
from ..enumerator import enumerate_seed, scoped_seed
from ..store import default_batch_store
from ..tool_selection import BatchToolSelectionError, resolve_batch_tool_names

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


class BatchCreateTool(Tool):
    """Seed a manifest from a seed_spec and start a batch job. Returns job_id."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="batch_create",
            description=(
                "Create a long-running batch job over MANY homogeneous items — e.g. "
                "classify videos by title, propose new names, batch-verify a "
                "list. Workers can inspect workspace files, perform public lookups, "
                "and report findings or proposed changes for review. They cannot run "
                "commands or change files. Supply a handler_prompt for each seed item. "
                "Returns job_id + total_items."
            ),
            category="automation",
            effect_class="external_write",
            parameters=[
                ToolParameter(
                    name="seed_spec", type=ParameterType.OBJECT, required=True,
                    description="Enumeration intent, e.g. {source:'fs', root, patterns:['*.mkv','*.mp4'], recursive}.",
                ),
                ToolParameter(
                    name="handler_prompt", type=ParameterType.STRING, required=True,
                    description="Instruction per item, e.g. suggest a file name and mark uncertain ones needs_review.",
                ),
                ToolParameter(
                    name="tools", type=ParameterType.ARRAY, array_item_type=ParameterType.STRING,
                    description="Approved reads to expose. Omit for the default set or use [] for reporting only.",
                ),
                ToolParameter(
                    name="title", type=ParameterType.STRING, required=False, default="Batch job",
                    description="Human-readable job title.",
                ),
                ToolParameter(
                    name="concurrency", type=ParameterType.INTEGER, required=False, default=3, min_value=1,
                    description=(
                        "How many items to process in parallel (independent background "
                        "runs). Default 3; capped by the global background concurrency, "
                        "always leaving one slot for other tasks."
                    ),
                ),
            ],
        )

    async def execute(
        self, parameters: Dict[str, Any], context: ToolExecutionContext
    ) -> ToolResult:
        if not is_foreground(context):
            return ToolResult(success=False, error="A foreground session is required", error_code="PERMISSION_DENIED")
        store = default_batch_store()
        driver = resolve_driver(self, store)
        if driver is None:
            return unavailable()
        seed_spec = parameters.get("seed_spec") or {}
        handler_prompt = parameters.get("handler_prompt")
        concurrency = parameters.get("concurrency", 3)
        if (
            not isinstance(handler_prompt, str) or not handler_prompt.strip()
            or type(concurrency) is not int or concurrency < 1
            or set(parameters) - {parameter.name for parameter in self.schema.parameters}
        ):
            return ToolResult(
                success=False, error="Use a handler_prompt, positive concurrency and declared parameters only",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        try:
            tools = resolve_batch_tool_names(parameters.get("tools"), registry=self._tool_registry_ref)
        except BatchToolSelectionError as exc:
            return ToolResult(
                success=False,
                error=str(exc),
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )

        try:
            seed_spec = await asyncio.to_thread(scoped_seed, seed_spec, context.workspace)
            inputs = enumerate_seed(seed_spec)
        except (ValueError, KeyError) as exc:
            return ToolResult(
                success=False, error=f"bad seed_spec: {exc}",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )

        job = await store.create_job(
            title=parameters.get("title") or "Batch job",
            owner=context.caller_user_id,
            origin_session_id=context.caller_session_id,
            origin_turn_id=context.env_vars.get("turn_id") or "",
            handler_config={"prompt": handler_prompt, "tools": tools},
            seed_spec=seed_spec,
            concurrency=concurrency,
        )
        try:
            total_items = await store.add_items(job.job_id, inputs)
            if await context.is_cancelled():
                raise asyncio.CancelledError
            if context.before_dispatch:
                await context.before_dispatch()
        except BaseException:
            await store.set_job_status(job.job_id, BatchJobStatus.FAILED)
            raise
        await store.set_job_status(job.job_id, BatchJobStatus.RUNNING)
        return await wake_job(driver, store, job.job_id, total_items=total_items)
