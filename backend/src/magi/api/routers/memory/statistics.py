"""Statistics response helpers for the memory API."""
from __future__ import annotations

import time
from typing import Any

from magi.memory.provider import get_memory_ingestion_statistics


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


async def build_layer_statistics(
    *,
    unified_memory: Any,
    l1_count: int,
    l2_relation_count: int,
    l2_assertion_count: int,
    l3_count: int,
    l4_count: int,
) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "l0": build_l0_statistics(getattr(unified_memory, "l0", None)),
        "l1": {"event_count": l1_count},
        "l2": {
            "relation_count": l2_relation_count,
            "assertion_count": l2_assertion_count,
        },
        "l3": {"summary_count": l3_count},
        "l4": {"skill_count": l4_count},
    }

    if (counters := get_memory_ingestion_statistics()) is not None:
        stats["integration"] = counters

    stats["l4"].setdefault("open_circuit_breakers", 0)
    stats["stored_records"] = l1_count + l2_relation_count + l2_assertion_count + l3_count + l4_count
    usage = unified_memory.storage_usage
    stats["disk_usage_bytes"] = await usage.measure_bytes() if usage is not None else None
    stats["attention"] = {
        "pending_assertions": 0,
        "open_circuit_breakers": stats["l4"].get("open_circuit_breakers", 0),
    }

    return stats
