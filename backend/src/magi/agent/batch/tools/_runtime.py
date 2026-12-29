"""Host authority for foreground batch commands and durable dispatch."""

from __future__ import annotations

import asyncio
from typing import Any

from magi_plugin_sdk import Tool, ToolResult
from magi_plugin_sdk.async_cleanup import finish_cleanup

from magi.core.tool_context import ToolExecutionContext

from ...background.provider import get_optional_background_task_manager
from ..contracts import BatchJob
from ..driver import BatchDriver
from ..store import BatchStore
from ..tool_selection import BatchToolRegistry


def is_foreground(context: ToolExecutionContext) -> bool:
    return bool(
        not context.task_id and context.execution_preset == "chat"
        and context.caller_user_id and context.caller_session_id
    )


async def owned_job(store: BatchStore, job_id: str, context: ToolExecutionContext) -> BatchJob | None:
    """Do not expose review evidence or decisions across conversations or to workers."""
    if not job_id or not is_foreground(context):
        return None
    job = await store.get_job(job_id)
    if job and job.owner == context.caller_user_id and job.origin_session_id == context.caller_session_id:
        return job
    return None


class BatchCommand(Tool):
    """Bind batch orchestration to the host's live read-only tool inventory."""

    def __init__(self, tools: BatchToolRegistry) -> None:
        self._tools = tools
        super().__init__()

    def resolve_driver(self, store: BatchStore) -> BatchDriver | None:
        manager = get_optional_background_task_manager()
        if manager is None or not manager.accepting_work:
            return None
        return BatchDriver(manager, tool_registry=self._tools, store_factory=lambda: store)


def concurrency_report(job: BatchJob) -> dict[str, int | None]:
    """Describe the current lease policy independently of actual active owners."""
    manager = get_optional_background_task_manager()
    return {
        "requested_concurrency": job.concurrency,
        "effective_concurrency": (
            job.concurrency_limit(manager.max_concurrent)
            if manager is not None and manager.accepting_work else None
        ),
    }


def unavailable() -> ToolResult:
    return ToolResult(
        success=False, error="Background service unavailable", error_code="UNAVAILABLE",
        metadata={"effect_state": "none"},
    )


async def wake_job(driver: BatchDriver, store: BatchStore, job_id: str, **details: Any) -> ToolResult:
    """Describe the committed command separately from the outcome of dispatch."""
    data = {"job_id": job_id, **details}
    try:
        started = await driver.kickoff(job_id)
    except asyncio.CancelledError:
        await finish_cleanup(driver.pause(job_id))
        raise
    except Exception as exc:
        await driver.pause(job_id)
        job = await store.get_job(job_id)
        return ToolResult(
            success=False, error=f"Batch command recorded but dispatch failed ({type(exc).__name__}). Check status.",
            error_code="BATCH_DISPATCH_FAILED",
            data={**data, **(concurrency_report(job) if job else {}), "status": job.status.value if job else "missing"},
        )
    job = await store.get_job(job_id)
    if job is None:
        return ToolResult(success=False, error="Batch unavailable", error_code="NOT_FOUND", data=data)
    return ToolResult(success=True, data={
        **data, **concurrency_report(job), "status": job.status.value, "started": started,
    })
