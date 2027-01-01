"""Host-owned tool scope and approval boundaries shared across entry points."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from magi.utils.workspace_access import SCOPED_TOOLS

_READS = frozenset({
    "current_time", "file_read", "file_list", "file_info", "file_diff", "verify", "grep", "glob",
    "weather", "web-search", "web-fetch", "request_reasoning_depth",
})
_WORKSPACE_EDITS = frozenset({"file_write", "file_edit", "file_rollback"})
_PERSONAL_READS = frozenset({"memory_query", "read_chat_attachment"})
_OWNER_TASK_TOOLS = frozenset({
    "attention_watch_query", "attention_watch_update", "personal_task_query", "personal_task_update",
})


EXTERNAL_SEND_NAMES = frozenset({
    "send_message", "send_email", "telegram_send", "email_send", "post_message",
    "publish_message", "notify_user", "notification_send", "sms_send", "send_sms", "send_notification",
})


def is_external_send(name: str) -> bool:
    """Require a fresh decision for recognized sends, including namespaced tools."""
    lowered = name.casefold()
    return any(marker in lowered for marker in EXTERNAL_SEND_NAMES)


def binds_approval_to_tool(name: str, arguments: Mapping[str, Any]) -> bool:
    """Bind one-time approval to the active implementation."""
    return (
        name == "attention_watch_update" or name.startswith("mcp__")
        or is_external_send(name) or runs_project_code(name, arguments)
    )


def has_delivery_identity(arguments: Mapping[str, Any], session_id: str | None) -> bool:
    """A durable send and its receipt need the same concrete routing identity."""
    fields = (session_id, arguments.get("channel_id"), arguments.get("recipient"), arguments.get("delivery_id"))
    return all(isinstance(value, str) and bool(value) and value.strip() == value for value in fields)


def run_allows_tool(preset: str, name: str, *, memory: bool = True) -> bool:
    """Narrow the selected catalog. A positive result never grants permission."""
    if name in _OWNER_TASK_TOOLS:
        return preset == "chat" and memory
    if name in {"memory_query", "trace_query"} and not memory:
        return False
    if preset == "chat":
        return True
    if name in _READS:
        return True
    if preset == "background" and name in {"task_query", "agent", "todo_write"}:
        return True
    if preset == "batch":
        return name == "batch_item_update"
    if preset == "child_workspace_write" and name in _WORKSPACE_EDITS:
        return True
    return name in _PERSONAL_READS and preset in {
        "background", "child_default", "child_read_only", "child_review", "child_workspace_write", "skill",
    }


def scoped_tools(preset: str, names: Iterable[str], *, memory: bool = True) -> list[str]:
    """Apply the same ceiling to initial, resumed, and expanded selections."""
    return [name for name in names if run_allows_tool(preset, name, memory=memory)]


def runs_project_code(name: str, arguments: Mapping[str, Any] | None) -> bool:
    """The project verifier loads executable code from the requested workspace."""
    return name == "verify" and arguments is not None and arguments.get("mode") == "project"


def scheduled_reads(names: object) -> list[str]:
    """Scheduled execution has no live chat grant or current attachments."""
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not run_allows_tool("scheduled", name, memory=False) for name in names
    ):
        raise ValueError("Scheduled tasks only support unattended reads without private recall")
    return list(dict.fromkeys(names))


def requires_scheduled_workspace(selected_tools: Iterable[str]) -> bool:
    """Return whether any selected scheduled tool accesses a bound workspace."""
    return any(name in SCOPED_TOOLS for name in selected_tools)
