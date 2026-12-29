"""Shared path normalization and deny-only traversal filters. The host authorizes access."""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Iterable

from .runtime_paths import DEFAULT_CHAT_WORKSPACE_DIRNAME, get_magi_home


DEFAULT_EXCLUDE_PATTERNS = (
    "node_modules",
    "dist",
    "build",
    ".git",
    ".venv",
    "__pycache__",
)


def expand_input_path(path: str | None, default: str = ".") -> str:
    """Expand user/env placeholders in a path string."""
    raw_path = default if path is None else str(path).strip()
    if not raw_path:
        raw_path = default
    return os.path.expandvars(os.path.expanduser(raw_path))


def resolve_path_from_workspace(
    path: str | None,
    *,
    workspace: str | None,
    default: str = ".",
) -> str:
    """Resolve a tool path relative to the active workspace when needed."""
    expanded_path = expand_input_path(path, default=default)
    if os.path.isabs(expanded_path):
        return os.path.normpath(expanded_path)

    expanded_workspace = expand_input_path(workspace, default=".")
    return os.path.normpath(os.path.join(expanded_workspace, expanded_path))


def has_hidden_path_component(path: str) -> bool:
    """Return True if any path segment is hidden (starts with a dot)."""
    normalized = path.replace("\\", "/")
    return any(part.startswith(".") for part in normalized.split("/") if part and part != ".")


def normalize_exclude_patterns(exclude: Iterable[str] | None) -> list[str]:
    """Normalize exclude patterns and drop empty values."""
    if exclude is None:
        return list(DEFAULT_EXCLUDE_PATTERNS)
    normalized: list[str] = []
    for item in exclude:
        value = str(item).strip()
        if value:
            normalized.append(value.replace("\\", "/").strip("/"))
    return normalized


def matches_exclude_path(path: str, exclude_patterns: Iterable[str]) -> bool:
    """Return True when the path matches any exclude pattern."""
    normalized_path = path.replace("\\", "/").removeprefix("./").lstrip("/")
    path_parts = [part for part in normalized_path.split("/") if part and part != "."]
    basename = path_parts[-1] if path_parts else normalized_path

    for raw_pattern in exclude_patterns:
        pattern = str(raw_pattern).strip()
        if not pattern:
            continue
        pattern = pattern.replace("\\", "/").strip("/")
        if not pattern:
            continue
        if pattern in path_parts:
            return True
        if normalized_path.startswith(pattern + "/"):
            return True
        if fnmatch.fnmatch(normalized_path, pattern):
            return True
        if fnmatch.fnmatch(basename, pattern):
            return True

    return False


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
    candidates: tuple[str, ...]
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


def valid_scan_pattern(pattern: str) -> bool:
    """Wildcard matching must never introduce a new root or parent traversal."""
    value = pattern.replace("\\", "/")
    return not (value.startswith("/") or ".." in value.split("/") or ":" in value)


def scan_exclusions(root: str) -> list[str]:
    """Return mandatory path exclusions that a caller's glob cannot override."""
    patterns = [".env", ".env.*", *_PROTECTED_PATHS]
    base = Path(root).resolve()
    home = Path(get_magi_home()).resolve()
    if home != base and home.is_relative_to(base):
        patterns.append(home.relative_to(base).as_posix())
    return patterns
