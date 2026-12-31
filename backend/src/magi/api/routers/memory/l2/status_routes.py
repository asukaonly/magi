"""L2 and background backlog/status API routes."""

from __future__ import annotations

import asyncio
from typing import Any

from .. import dependencies
from ..helpers import build_l2_pending_breakdown
from ..router import memory_router
from .status import build_l2_statistics_response, default_projection_backlog, read_background_pending


@memory_router.get("/l2/statistics")
async def get_l2_statistics() -> dict[str, Any]:
    """Get L2 cognition statistics."""
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.l2 is None:
        return build_l2_statistics_response(
            relation_count=0, assertion_count=0, pipeline_stats={},
            projection_backlog=default_projection_backlog(), db_path=None,
        )
    relations, assertions, projection = await asyncio.gather(
        memory.l2.count_relationships(), memory.l2.count_tom_assertions(), memory.get_l2_projection_backlog(),
    )
    return build_l2_statistics_response(
        relation_count=relations,
        assertion_count=assertions,
        pipeline_stats=memory.get_l2_pipeline_stats(),
        projection_backlog=projection,
        db_path=memory.l2.db_path,
    )


@memory_router.get("/l2/pending")
async def get_l2_pending() -> dict[str, Any]:
    """Get calculated L2 queue backlog for quick polling."""
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.l2 is None:
        return {"is_running": False, **build_l2_pending_breakdown({})}
    pipeline = memory.get_l2_pipeline_stats()
    projection = await memory.get_l2_projection_backlog()
    return {"is_running": pipeline["is_running"], **build_l2_pending_breakdown(pipeline, projection)}


@memory_router.get("/background/pending")
async def get_background_pending() -> dict[str, Any]:
    """Get lightweight backlog stats for background memory workers."""
    return await read_background_pending(dependencies._resolve_unified_memory())
