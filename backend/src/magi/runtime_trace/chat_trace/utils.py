"""Pure helper functions for chat execution trace read models."""

from __future__ import annotations

from collections.abc import Iterable
import json
from typing import Any, Optional

from magi_plugin_sdk.storage_models.chat_terminal import TERMINAL_CHAT_STATUSES


def parse_json_object(raw_value: Any) -> dict[str, Any]:
    if not raw_value:
        return {}
    try:
        parsed = json.loads(str(raw_value))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def parse_json_value(raw_value: Any) -> Any:
    if not raw_value:
        return None
    if not isinstance(raw_value, str):
        return raw_value
    try:
        return json.loads(raw_value)
    except Exception:
        return raw_value


def map_trace_kind(node_type: str) -> str:
    mapping = {
        "llm_call": "llm",
        "tool_call": "tool",
        "worker_dispatch": "dispatch",
        "worker_attempt": "attempt",
        "response_emit": "response",
        "rhythm_processing": "rhythm",
        "skill_call": "skill",
    }
    return mapping.get(node_type, node_type or "step")


def default_trace_label(node_type: str) -> str:
    return str(node_type or "step").replace("_", " ").strip().title() or "Step"


def compact_value(value: Any) -> str:
    if isinstance(value, dict):
        summary = str(value.get("summary") or value.get("result_preview") or "").strip()
        if summary:
            return summary[:240]
        content_preview = str(
            value.get("content_preview") or value.get("stdout_preview") or ""
        ).strip()
        if content_preview:
            return content_preview[:240]
    if isinstance(value, list):
        return f"{len(value)} items"
    text = str(value or "").strip()
    return text[:240]


def ms_to_seconds(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return max(0.0, float(value) / 1000.0)
    except (TypeError, ValueError):
        return None


def tool_event_status(payload: dict[str, Any]) -> str:
    if "success" in payload:
        return "completed" if bool(payload.get("success")) else "failed"
    result = str(payload.get("result") or "").strip().lower()
    return "completed" if result == "success" else "failed" if result == "failed" else "running"


def tool_event_result_preview(payload: dict[str, Any]) -> str:
    if "data" in payload:
        return compact_value(payload.get("data"))
    result = str(payload.get("result") or "").strip()
    if result:
        return result
    return compact_value(payload.get("tool_params"))


def tool_event_arguments(payload: dict[str, Any]) -> dict[str, Any]:
    if isinstance(payload.get("arguments"), dict):
        return payload["arguments"]
    if isinstance(payload.get("tool_params"), dict):
        return payload["tool_params"]
    return {}


def normalize_status(status: str) -> str:
    lowered = str(status or "running").strip().lower()
    if lowered in {"completed", "ok", "success", "succeeded", "done"}:
        return "completed"
    if lowered in {"failed", "error", "errored", "timeout", "timed_out"}:
        return "failed"
    if lowered in TERMINAL_CHAT_STATUSES:
        return lowered
    if lowered in {"pending", "suspended"}:
        return lowered
    return "running"


def derive_children_status(children: list[Any]) -> str:
    if not children:
        return "running"
    statuses = {child.status for child in children}
    if "running" in statuses or "pending" in statuses:
        return "running"
    for status in ("uncertain", "failed", "blocked", "partial", "suspended", "cancelled", "interrupted", "merged"):
        if status in statuses:
            return status
    return "completed" if statuses == {"completed"} else "uncertain"


def count_step_statuses(statuses: Iterable[str]) -> tuple[int, int, int]:
    """Only explicitly completed work contributes to the completed count."""
    active = completed = failed = 0
    for status in statuses:
        active += status in {"running", "pending"}
        completed += status == "completed"
        failed += status == "failed"
    return active, completed, failed


def is_terminal_status(status: str) -> bool:
    return status in TERMINAL_CHAT_STATUSES


def optional_text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def safe_int(value: Any, *, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
