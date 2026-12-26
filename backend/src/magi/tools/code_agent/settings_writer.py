"""Write user-level and project-level code_agent settings TOML files.

All writes are atomic (tempfile + os.replace via
``magi_plugin_sdk.fs.atomic_write_text``). Patches are
deep-merged into the existing TOML so partial PATCH calls from the API
don't clobber unrelated keys.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import tomli_w

from magi_plugin_sdk.fs import atomic_write_text
from ._user_paths import code_agent_settings_path
from .settings import (
    CodeAgentSettings,
    ProjectCodeAgentPreferences,
    project_settings_path,
    _deep_merge,
    _read_optional_toml,
    settings_guard,
)


def _write_toml(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = tomli_w.dumps(payload)
    atomic_write_text(path, serialized)


def write_user_settings(patch: dict[str, Any]) -> Path:
    """Deep-merge ``patch`` into ``~/.magi/code_agent.toml``."""
    with settings_guard():
        target = code_agent_settings_path()
        merged = _deep_merge(_read_optional_toml(target), patch)
        CodeAgentSettings.model_validate(merged)
        _write_toml(target, merged)
        return target


def write_project_settings(workspace_root: Path | str, patch: dict[str, Any]) -> Path:
    """Deep-merge ``patch`` into ``<workspace>/.magi/code_agent.toml``."""
    with settings_guard():
        target = project_settings_path(workspace_root)
        merged = _deep_merge(_read_optional_toml(target), patch)
        ProjectCodeAgentPreferences.model_validate(merged)
        _write_toml(target, merged)
        return target


def reset_project_settings(workspace_root: Path | str) -> None:
    """Remove the project-level toml; no-op when missing."""
    with settings_guard():
        target = project_settings_path(workspace_root)
        if target.is_file():
            target.unlink()


__all__ = [
    "reset_project_settings",
    "write_project_settings",
    "write_user_settings",
]
