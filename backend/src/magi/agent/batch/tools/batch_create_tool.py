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
                "commands or change files. Provide either handler_prompt (an inline "
                "instruction — easiest) OR `handler_ref` (a skill name). Seeds a manifest "
                "from `seed_spec` and drives each item through that handler. "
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
                    name="handler_prompt", type=ParameterType.STRING, required=False,
                    description=(
                        "Inline instruction for processing ONE item (use this for quick/"
                        "one-off jobs instead of writing a skill). e.g. 'Look up the movie "
                        "for this file via web search, suggest the name \"Title (Year) - Genre "
                        "- Cast\"; if unsure, mark needs_review.'"
                    ),
                ),
                ToolParameter(
                    name="handler_ref", type=ParameterType.STRING, required=False, default="inline",
                    description="Skill name to process one item. Defaults to 'inline' when handler_prompt is given.",
                ),
                ToolParameter(
                    name="handler_config", type=ParameterType.OBJECT, required=False, default={},
                    description=(
                        "Handler options, e.g. {dry_run:true}. An optional `tools` array "
                        "selects approved reads. The reporting tool is always included."
                    ),
                ),
                ToolParameter(
                    name="title", type=ParameterType.STRING, required=False, default="Batch job",
                    description="Human-readable job title.",
                ),
                ToolParameter(
                    name="concurrency", type=ParameterType.INTEGER, required=False, default=3,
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
        handler_ref = parameters.get("handler_ref") or "inline"
        if not handler_prompt and handler_ref == "inline":
            return ToolResult(
                success=False,
                error="provide handler_prompt (inline instruction) or handler_ref (skill name)",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )

        handler_config = dict(parameters.get("handler_config") or {})
        registry = getattr(self, "_tool_registry_ref", None)
        try:
            handler_config["tools"] = resolve_batch_tool_names(
                handler_config.get("tools"),
                registry=registry,
            )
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

        if handler_prompt:
            handler_config["prompt"] = handler_prompt  # inline handler; no skill needed

        job = await store.create_job(
            title=parameters.get("title") or "Batch job",
            owner=context.caller_user_id,
            origin_session_id=context.caller_session_id,
            origin_turn_id=context.env_vars.get("turn_id") or "",
            handler_ref=handler_ref,
            handler_config=handler_config,
            seed_spec=seed_spec,
            concurrency=int(parameters.get("concurrency") or 3),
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
