"""Host-owned ceilings for unattended runs without an isolated process sandbox."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

_READS = frozenset({
    "current_time", "file_read", "file_list", "file_info", "file_diff", "verify", "grep", "glob",
    "weather", "web-search", "web-fetch", "request_reasoning_depth",
})
_WORKSPACE_EDITS = frozenset({"file_write", "file_edit", "file_rollback"})
_PERSONAL_READS = frozenset({"memory_query", "read_chat_attachment"})


def run_allows_tool(preset: str, name: str, *, memory: bool = True) -> bool:
    """Narrow the selected catalog. A positive result never grants permission."""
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
