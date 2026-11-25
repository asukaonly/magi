"""Runtime topology status helpers for health and readiness endpoints."""

from __future__ import annotations

from typing import Any

from ...bootstrap.runtime_startup_state import get_runtime_startup_snapshot
from ...core.container import optional_binding as _resolve_binding
from ..runtime_dependencies import get_api_runtime_dependencies
from magi.core.runtime_bindings import require_runtime_command_queue

DEFAULT_PENDING_COMMAND_WARNING_THRESHOLD = 100
INFRASTRUCTURE_PROVIDER_NAMES = (
    "runtime_command_queue",
    "chat_store",
    "message_bus",
    "runtime_trace_store",
)


async def get_runtime_system_status(app: Any) -> dict[str, Any]:
    """Return a topology-aware runtime status payload for transport endpoints."""
    api_ready = bool(getattr(getattr(app, "state", None), "backend_ready", True))
    pending_commands = await _get_pending_commands()
    queue_backlog_healthy = (
        pending_commands is None or pending_commands <= DEFAULT_PENDING_COMMAND_WARNING_THRESHOLD
    )
    startup_snapshot = get_runtime_startup_snapshot()
    worker_ready, runtime_status = _get_local_worker_status(startup_snapshot)
    infrastructure_ready = all(
        _resolve_binding(name) is not None for name in INFRASTRUCTURE_PROVIDER_NAMES
    )
    owner = _resolve_binding("runtime_orchestrator")
    capabilities = owner.snapshot() if owner is not None else {}
    dependencies = get_api_runtime_dependencies()
    llm_ready = (
        capabilities.get("runtime_llm", {}).get("state") == "ready"
        and dependencies.llm_adapter_ready
        and not dependencies.full_clear_recovery_pending
    )
    agent_runtime_ready = (
        _resolve_binding("agent_runtime") is not None
        and capabilities.get("runtime_exports", {}).get("state") == "ready"
        and capabilities.get("runtime_command_processor", {}).get("state") == "ready"
    )
    runtime_ready = worker_ready and infrastructure_ready and llm_ready and agent_runtime_ready
    storage_ready = capabilities.get("runtime_memory_exports", {}).get("state") == "ready"

    startup_state = startup_snapshot.startup_state
    deferred_reason = startup_snapshot.reason
    startup_detail = startup_snapshot.detail

    if startup_state == "offline" and runtime_status != "offline":
        startup_state = runtime_status

    capabilities_healthy = not any(state["state"] == "failed" for state in capabilities.values())
    if runtime_ready and queue_backlog_healthy and capabilities_healthy:
        status = "ready"
    else:
        status = "degraded"

    return {
        "api_ready": api_ready,
        "status": status,
        "service_ready": api_ready and infrastructure_ready,
        "runtime_ready": runtime_ready,
        "storage_ready": storage_ready,
        "capabilities": capabilities,
        "worker_ready": worker_ready,
        "infrastructure_ready": infrastructure_ready,
        "llm_ready": llm_ready,
        "agent_runtime_ready": agent_runtime_ready,
        "runtime_status": runtime_status,
        "startup_state": startup_state,
        "deferred_reason": deferred_reason,
        "startup_detail": startup_detail,
        "queue_backlog_healthy": queue_backlog_healthy,
        "pending_commands": pending_commands,
    }


async def _get_pending_commands() -> int | None:
    try:
        queue = require_runtime_command_queue()
        stats = await queue.get_stats()
    except Exception:
        return None
    return int(stats.get("pending_count", 0) or 0)


def _get_local_worker_status(startup_snapshot: Any) -> tuple[bool, str]:
    runtime_status = (
        str(getattr(startup_snapshot, "startup_state", None) or "offline").strip()
        or "offline"
    )
    worker_ready = runtime_status in {"ready", "deferred", "starting", "failed"}
    return worker_ready, runtime_status
