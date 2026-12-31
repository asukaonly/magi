"""Memory dashboard API route."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException, Query, status

from magi.memory.event_contracts import RetentionClass
from magi.memory.l2.assertion_display import decorate_assertion_display
from magi.memory.l2.profile_protection import is_private_trait

from . import dependencies
from .helpers import CANONICAL_SELF_ENTITY_ID, memory_t
from .l2.status import read_background_pending
from .router import memory_router
from .statistics import build_layer_statistics, zero_count

if TYPE_CHECKING:
    from magi.memory.l1.event_store import L1EventStore
    from magi.memory.l2.store import L2CognitionStore
    from magi.memory.unified_store import UnifiedMemoryStore


def _start_of_local_today() -> float:
    now = datetime.now().astimezone()
    return now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _project_source_count(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "source": str(row.get("source") or ""),
        "event_count": int(row.get("event_count") or 0),
        "avg_importance": float(row.get("avg_importance") or 0.0),
        "first_event_at": row.get("min_timestamp"),
        "last_event_at": row.get("max_timestamp"),
    }


async def _sources(l1: L1EventStore | None) -> list[dict[str, Any]]:
    if l1 is None:
        return []
    rows = await l1.summarize_event_sources(
        cognition_eligible=True, exclude_retention_class=RetentionClass.DISPOSABLE.label,
    )
    return [_project_source_count(row) for row in rows]


async def _preview(l2: L2CognitionStore | None, limit: int, offset: int) -> dict[str, Any]:
    total = 0
    items: list[dict[str, Any]] = []
    if l2 is not None:
        filters: dict[str, Any] = {
            "entity_id": CANONICAL_SELF_ENTITY_ID, "entity_type": "user", "pending_group": "preview",
            "include_expired": False, "include_inactive": False,
        }
        total, rows = await asyncio.gather(
            l2.count_tom_assertions(**filters),
            l2.list_tom_assertions(**filters, limit=limit, offset=offset),
        )
        # The store filters before pagination. Enforce privacy at the public boundary as well.
        items = await decorate_assertion_display(
            l2.db_path, [row for row in rows if not is_private_trait(str(row.get("trait_name") or ""))],
        )
    return {"items": items, "total": total, "limit": limit, "offset": offset}


async def _today(memory: UnifiedMemoryStore) -> dict[str, int | None]:
    start = _start_of_local_today()
    l1, l2, l3 = memory.l1, memory.l2, memory.l3
    events, assertions, summaries = await asyncio.gather(
        l1.count_events(start_time=start) if l1 else zero_count(),
        l2.count_tom_assertions(
            temporal_clause=("first_inferred_at >= ?", [start]), include_expired=False, include_inactive=False,
        ) if l2 else zero_count(),
        l3.count_summaries(start_time=start) if l3 else zero_count(),
    )
    return {
        "stored_records": events + assertions + summaries,
        "l1_events": events,
        "l2_assertions": assertions,
        "l3_summaries": summaries,
        "disk_usage_bytes": None,
    }


@memory_router.get("/dashboard")
async def get_memory_dashboard(
    pending_limit: int = Query(default=8, ge=1, le=500),
    pending_offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """Read the same layer totals and live worker status shown by their dedicated endpoints."""
    memory = dependencies._resolve_unified_memory()
    if memory is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=memory_t("memory.errors.system_uninitialized", "Memory system not initialized"),
        )
    statistics, today, sources, preview, backlog = await asyncio.gather(
        build_layer_statistics(memory),
        _today(memory),
        _sources(memory.l1),
        _preview(memory.l2, pending_limit, pending_offset),
        read_background_pending(memory, include_total=True),
    )
    statistics["attention"]["pending_assertions"] = preview["total"]
    return {
        "statistics": statistics,
        "source_counts": sources,
        "attention": statistics["attention"],
        "processing_backlog": backlog,
        "deltas": {"today": today},
        "pending_assertions": preview,
    }
