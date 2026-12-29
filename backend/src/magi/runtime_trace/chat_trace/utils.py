"""Pure helper functions for chat execution trace read models."""

from __future__ import annotations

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


def ms_to_seconds(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return max(0.0, float(value) / 1000.0)
    except (TypeError, ValueError):
        return None


def turn_status(value: object) -> str:
    if isinstance(value, str) and (value in TERMINAL_CHAT_STATUSES or value in {"pending", "running", "suspended"}):
        return value
    return "unknown"


def span_status(value: object) -> str:
    """Translate the observation protocol without granting it turn authority."""
    if value == "ok":
        return "completed"
    if value == "error":
        return "failed"
    return turn_status(value)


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


def optional_text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def safe_int(value: Any, *, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
