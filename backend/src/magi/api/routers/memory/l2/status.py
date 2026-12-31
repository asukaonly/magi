"""L2 status response helpers for the memory API."""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Mapping

from ..helpers import build_embedding_pending, build_l2_pending_breakdown
from ..post_turn_status import with_post_turn_processing

if TYPE_CHECKING:
    from magi.memory.unified_store import UnifiedMemoryStore


def default_projection_backlog() -> dict[str, int]:
    return {"pending": 0, "claimed": 0, "completed": 0, "failed": 0}


def build_l2_statistics_response(
    *,
    relation_count: int,
    assertion_count: int,
    pipeline_stats: Mapping[str, Any],
    projection_backlog: Mapping[str, Any],
    db_path: str | None,
) -> dict[str, Any]:
    return {
        "is_running": bool(pipeline_stats.get("is_running", False)),
        "relation_count": relation_count,
        "assertion_count": assertion_count,
        "extract_enqueued": int(pipeline_stats.get("extract_enqueued", 0)),
        "extract_active": int(pipeline_stats.get("extract_active", 0)),
        "extract_completed": int(pipeline_stats.get("extract_completed", 0)),
        "extract_failed": int(pipeline_stats.get("extract_failed", 0)),
        "extract_skipped": int(pipeline_stats.get("extract_skipped", 0)),
        "reconcile_enqueued": int(pipeline_stats.get("reconcile_enqueued", 0)),
        "reconcile_active": int(pipeline_stats.get("reconcile_active", 0)),
        "reconcile_completed": int(pipeline_stats.get("reconcile_completed", 0)),
        "reconcile_failed": int(pipeline_stats.get("reconcile_failed", 0)),
        "snapshot_enqueued": int(pipeline_stats.get("snapshot_enqueued", 0)),
        "snapshot_active": int(pipeline_stats.get("snapshot_active", 0)),
        "snapshot_completed": int(pipeline_stats.get("snapshot_completed", 0)),
        "snapshot_failed": int(pipeline_stats.get("snapshot_failed", 0)),
        "relations_written": int(pipeline_stats.get("relations_written", 0)),
        "assertions_written": int(pipeline_stats.get("assertions_written", 0)),
        "extract_by_evidence_class": dict(pipeline_stats.get("extract_by_evidence_class", {})),
        "skip_by_reason": dict(pipeline_stats.get("skip_by_reason", {})),
        "projection_backlog": dict(projection_backlog),
        "db_path": db_path,
    }


async def read_background_pending(
    memory: UnifiedMemoryStore | None, *, include_total: bool = False,
) -> dict[str, Any]:
    """Read one backlog for both polling and dashboard presentation."""
    if memory is None:
        pipeline, projection, edges = {}, default_projection_backlog(), {"pending": 0}
        l1 = l3 = l4 = None
    else:
        pipeline = memory.get_l2_pipeline_stats()
        projection, edges = await asyncio.gather(
            memory.get_l2_projection_backlog(), memory.get_l2_edge_embedding_backlog(),
        )
        l1, l3, l4 = memory.l1, memory.l3, memory.l4
    backlog = build_background_pending_response(
        l2_pending=build_l2_pending_breakdown(pipeline, projection),
        l2_edge_pending=edges,
        l1_pending=build_embedding_pending(l1.get_statistics() if l1 else None),
        l3_pending=build_embedding_pending(l3.get_statistics() if l3 else None),
        l4_pending=build_embedding_pending(l4.get_statistics() if l4 else None),
        include_total=include_total,
    )
    return await with_post_turn_processing(backlog)


def build_background_pending_response(
    *,
    l2_pending: Mapping[str, int],
    l2_edge_pending: Mapping[str, int],
    l1_pending: Mapping[str, Any],
    l3_pending: Mapping[str, Any],
    l4_pending: Mapping[str, Any],
    include_total: bool = False,
) -> dict[str, Any]:
    total = (
        l2_pending["extract_pending"] + l2_pending["reconcile_pending"] + l2_pending["snapshot_pending"]
        + l2_edge_pending["pending"] + l1_pending["pending"] + l3_pending["pending"] + l4_pending["pending"]
    )
    return {
        "l2": dict(l2_pending),
        "l2_edge_embeddings": dict(l2_edge_pending),
        "l1_embeddings": dict(l1_pending),
        "l3_embeddings": dict(l3_pending),
        "l4_embeddings": dict(l4_pending),
        "all_idle": total == 0 and l2_pending["projection_failed"] == 0,
        **({"total_pending": total} if include_total else {}),
    }
