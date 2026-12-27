"""Host-owned path boundaries shared by permission classification and execution."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from magi_plugin_sdk.runtime_paths import get_magi_home
from magi_plugin_sdk.tools import ToolErrorCode

from .path_utils import expand_input_path, resolve_path_from_workspace
from .runtime import DEFAULT_CHAT_WORKSPACE_DIRNAME


_PROTECTED_PATHS = (
    ".ssh", ".aws", ".gnupg", ".config/gh/hosts.yml", ".netrc", ".magi", ".git",
    "Library/LaunchAgents", "Library/LaunchDaemons", ".bashrc", ".zshrc", ".profile",
    ".kube", ".npmrc", ".pypirc", ".docker",
)
_PROTECTED_MARKERS = tuple(f"/{path.lower()}/" for path in _PROTECTED_PATHS)


def is_sensitive_user_path(path: str, workspace: str | None) -> bool:
    try:
        resolved = os.path.realpath(resolve_path_from_workspace(path, workspace=workspace))
    except ValueError:
        return True
    home = Path(get_magi_home()).resolve()
    target = Path(resolved)
    # Keep host settings private even when the workspace contains the application home.
    if target.is_relative_to(home):
        managed = home / DEFAULT_CHAT_WORKSPACE_DIRNAME
        if not target.is_relative_to(managed):
            return True
        candidates = (str(target.relative_to(managed)),)
    else:
        candidates = (path, resolved)
    for candidate in candidates:
        normalized = "/" + candidate.replace("\\", "/").strip("/").lower() + "/"
        if any(marker in normalized for marker in _PROTECTED_MARKERS):
            return True
        if any(part == ".env" or part.startswith(".env.") for part in normalized.split("/")):
            return True
    return False


def is_outside_workspace(path: str, workspace: str | None) -> bool:
    if not path:
        return False
    try:
        expanded_path = expand_input_path(path)
        if workspace:
            resolved_target = os.path.realpath(
                resolve_path_from_workspace(path, workspace=workspace)
            )
            resolved_workspace = os.path.realpath(expand_input_path(workspace))
            return os.path.commonpath([resolved_target, resolved_workspace]) != resolved_workspace
        return os.path.isabs(expanded_path) or path.strip().startswith("~")
    except ValueError:
        return True


_FILE_TOOLS = frozenset({
    "file_edit", "file_write", "file_rollback", "file_read", "file_info", "file_list",
    "file_diff", "grep", "glob",
})
SCOPED_TOOLS = _FILE_TOOLS | {"verify", "batch_create", "prepare_chat_attachments", "bash", "powershell"}


def _targets(name: str, arguments: dict[str, Any]) -> list[Any]:
    if name in _FILE_TOOLS:
        return [arguments.get("path", ".")]
    if name in {"bash", "powershell"}:
        return [arguments.get("cwd", ".")]
    if name == "batch_create":
        seed = arguments.get("seed_spec")
        return [seed.get("root", ".")] if isinstance(seed, dict) else []
    if name in {"verify", "prepare_chat_attachments"}:
        paths = arguments.get("paths" if name == "verify" else "file_paths")
        return paths if isinstance(paths, list) else []
    return []


def valid_scan_pattern(pattern: str) -> bool:
    """Wildcard matching must never introduce a new root or parent traversal."""
    value = pattern.replace("\\", "/")
    return not (value.startswith("/") or ".." in value.split("/") or ":" in value)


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


def scan_exclusions(root: str) -> list[str]:
    """Return mandatory path exclusions that a caller's glob cannot override."""
    patterns = [".env", ".env.*", *_PROTECTED_PATHS]
    base = Path(root).resolve()
    home = Path(get_magi_home()).resolve()
    if home != base and home.is_relative_to(base):
        patterns.append(home.relative_to(base).as_posix())
    return patterns
