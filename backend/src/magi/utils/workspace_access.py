"""Host-owned path boundaries shared by permission classification and execution."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from magi_plugin_sdk.tools import ToolErrorCode
from magi_plugin_sdk.workspace_paths import is_outside_workspace, is_sensitive_user_path, valid_scan_pattern


_FILE_TOOLS = frozenset({
    "file_edit", "file_write", "file_rollback", "file_read", "file_info", "file_list",
    "file_diff", "grep", "glob",
})
SCOPED_TOOLS = _FILE_TOOLS | {"image-generation", "verify", "batch_create", "prepare_chat_attachments", "bash", "powershell"}


def _targets(name: str, arguments: dict[str, Any]) -> list[Any]:
    if name in _FILE_TOOLS:
        return [arguments.get("path", ".")]
    if name in {"bash", "powershell"}:
        return [arguments.get("cwd", ".")]
    if name == "image-generation":
        return ["generated_images"]
    if name == "batch_create":
        seed = arguments.get("seed_spec")
        return [seed.get("root", ".")] if isinstance(seed, dict) else []
    if name in {"verify", "prepare_chat_attachments"}:
        paths = arguments.get("paths" if name == "verify" else "file_paths")
        return paths if isinstance(paths, list) else []
    return []


@dataclass(frozen=True, slots=True)
class WorkspaceViolation:
    """A rejection with a stable category and a safe explanation for the caller."""

    code: ToolErrorCode
    message: str


def workspace_error(name: str, arguments: dict[str, Any], workspace: str | None) -> WorkspaceViolation | None:
    """Check all targets against the actual workspace without disclosing resolved secrets."""
    if name not in SCOPED_TOOLS:
        return None
    if name in {"glob", "grep"} and not valid_scan_pattern(
        str(arguments.get("glob" if name == "grep" else "pattern", ""))
    ):
        return WorkspaceViolation(
            ToolErrorCode.INVALID_PARAMETERS, "Workspace guardrail: scan patterns must stay within the selected directory.",
        )
    if not workspace:
        return WorkspaceViolation(
            ToolErrorCode.POLICY_BLOCKED, "Workspace guardrail: select a workspace before accessing local files.",
        )
    for raw in _targets(name, arguments):
        if (
            not isinstance(raw, str) or not raw or raw.strip() != raw or "\x00" in raw
            or ".." in Path(raw).parts
        ):
            return WorkspaceViolation(
                ToolErrorCode.INVALID_PATH, "Workspace guardrail: expected a local path.",
            )
        if name == "prepare_chat_attachments" and not os.path.isabs(raw):
            return WorkspaceViolation(
                ToolErrorCode.INVALID_PATH, "Workspace guardrail: attachment paths must be absolute.",
            )
        if os.path.expandvars(raw) != raw or is_outside_workspace(raw, workspace):
            return WorkspaceViolation(
                ToolErrorCode.ACCESS_DENIED, "Workspace guardrail: select a workspace containing the requested path.",
            )
        if is_sensitive_user_path(raw, workspace):
            return WorkspaceViolation(
                ToolErrorCode.ACCESS_DENIED, "Workspace guardrail: protected data cannot be accessed through file tools.",
            )
    return None
