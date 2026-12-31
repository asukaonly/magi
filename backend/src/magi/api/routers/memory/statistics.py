"""Statistics response helpers for the memory API."""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from magi.memory.provider import get_memory_ingestion_statistics

if TYPE_CHECKING:
    from magi.memory.unified_store import UnifiedMemoryStore


def build_l0_statistics(l0_store: Any) -> dict[str, Any]:
    if not l0_store:
        return {
            "active_sessions": 0,
            "total_attention_items": 0,
            "active_attention_items": 0,
            "background_attention_items": 0,
            "resolved_attention_items": 0,
            "superseded_attention_items": 0,
        }

    sessions = l0_store._sessions
    now = time.time()
    status_counts = {
        "active": 0,
        "background": 0,
        "resolved": 0,
        "superseded": 0,
    }
    for session_id in sessions:
        for item in l0_store._attention_items.get(session_id, {}).values():
            expires_at = item.get("expires_at")
            if expires_at is not None and float(expires_at) <= now:
                continue
            status = str(item.get("status") or "")
            if status in status_counts:
                status_counts[status] += 1

    return {
        "active_sessions": len([session for session in sessions.values() if session.get("status") == "active"]),
        "total_attention_items": sum(status_counts.values()),
        "active_attention_items": status_counts["active"],
        "background_attention_items": status_counts["background"],
        "resolved_attention_items": status_counts["resolved"],
        "superseded_attention_items": status_counts["superseded"],
    }


async def zero_count() -> int:
    """A disabled layer has no records to count."""
    return 0


async def build_layer_statistics(unified_memory: UnifiedMemoryStore) -> dict[str, Any]:
    """Read the same store totals for the dashboard and statistics endpoints."""
    l1, l2, l3, l4 = unified_memory.l1, unified_memory.l2, unified_memory.l3, unified_memory.l4
    l1_count, l2_relation_count, l2_assertion_count, l3_count, l4_count = await asyncio.gather(
        l1.count_events() if l1 else zero_count(),
        l2.count_relationships() if l2 else zero_count(),
        l2.count_tom_assertions() if l2 else zero_count(),
        l3.count_summaries() if l3 else zero_count(),
        l4.count_skills() if l4 else zero_count(),
    )
    stats: dict[str, Any] = {
        "l0": build_l0_statistics(unified_memory.l0),
        "l1": {"event_count": l1_count},
        "l2": {
            "relation_count": l2_relation_count,
            "assertion_count": l2_assertion_count,
        },
        "l3": {"summary_count": l3_count},
        "l4": {"skill_count": l4_count, "open_circuit_breakers": 0},
    }

    if (counters := get_memory_ingestion_statistics()) is not None:
        stats["integration"] = counters

    stats["stored_records"] = l1_count + l2_relation_count + l2_assertion_count + l3_count + l4_count
    usage = unified_memory.storage_usage
    stats["disk_usage_bytes"] = await usage.measure_bytes() if usage is not None else None
    stats["attention"] = {
        "pending_assertions": 0,
        "open_circuit_breakers": stats["l4"]["open_circuit_breakers"],
    }

    return stats
