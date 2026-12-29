"""Settings loader for code_agent.

User-level: ``~/.magi/code_agent.toml``.
Project-level override: ``<workspace>/.magi/code_agent.toml``.
Project preferences cannot grant permission or control executable settings.
"""
from __future__ import annotations

import sys
import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Annotated, Any, Iterator, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from ._user_paths import code_agent_settings_path


ModelChoice = Annotated[str, StringConstraints(max_length=256, pattern=r"^([a-zA-Z0-9][a-zA-Z0-9._:/@+\[\]-]*)?$")]
ToolRule = Annotated[str, StringConstraints(
    max_length=512, pattern=r"^[a-zA-Z][a-zA-Z0-9_]*(\([^(),\x00-\x1f]+\))?$",
)]
DefaultAdapterName = Literal["auto", "claude_code", "codex"]
_SETTINGS_LOCK = RLock()


@contextmanager
def settings_guard() -> Iterator[None]:
    """Keep two-level reads and atomic write receipts in one critical section."""
    with _SETTINGS_LOCK:
        yield


def project_settings_path(workspace_root: Path | str) -> Path:
    """Reject a project path that aliases a different settings owner."""
    target = Path(workspace_root).resolve() / ".magi" / "code_agent.toml"
    if target.parent.is_symlink() or target.is_symlink() or target.resolve() == code_agent_settings_path().resolve():
        raise PermissionError("Invalid project settings location")
    return target


def settings_revision(workspace_root: Path | str | None) -> str:
    """Version both layers so hidden project overrides cannot mask user edits."""
    with settings_guard():
        workspace = Path(workspace_root).resolve() if workspace_root else None
        snapshot = {
            "workspace": str(workspace) if workspace else None,
            "user": _read_optional_toml(code_agent_settings_path()),
            "project": _read_optional_toml(project_settings_path(workspace)) if workspace else None,
        }
        return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _load_toml(text: str) -> dict[str, Any]:
    if sys.version_info >= (3, 11):
        import tomllib
        return tomllib.loads(text)
    import tomli
    return tomli.loads(text)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ClaudeCodeSettings(_Frozen):
    binary_path: str = ""
    default_model: ModelChoice = ""
    max_budget_usd: float = Field(default=5.0, gt=0, allow_inf_nan=False)
    allowed_tools: tuple[ToolRule, ...] = Field(
        default=("Read", "Edit", "Write", "Grep", "Glob", "Bash(git diff*)", "Bash(git status*)", "Bash(pytest*)"),
        max_length=128,
    )
    disallowed_tools: tuple[ToolRule, ...] = Field(
        default=("Bash(git push*)", "Bash(git commit*)", "Bash(rm*)"), max_length=128,
    )


class CodexSettings(_Frozen):
    binary_path: str = ""
    default_model: ModelChoice = ""
    sandbox: Literal["read-only", "workspace-write"] = "workspace-write"
    ask_for_approval: Literal["never", "on-request", "untrusted"] = "never"


class _TimeoutSettings(_Frozen):
    default_timeout_s: int = Field(default=600, ge=60, le=3600)


class ConstraintsSettings(_TimeoutSettings):
    forbid_paths: list[str] = Field(
        default_factory=lambda: [".env", ".env.*", "secrets/", "*.pem", "id_rsa*"]
    )
    forbid_git_commit: bool = True
    forbid_git_push: bool = True


class CodeAgentSettings(_Frozen):
    enabled: bool = False
    default_adapter: DefaultAdapterName = "auto"
    claude_code: ClaudeCodeSettings = Field(default_factory=ClaudeCodeSettings)
    codex: CodexSettings = Field(default_factory=CodexSettings)
    constraints: ConstraintsSettings = Field(default_factory=ConstraintsSettings)
    auto_apply: bool = False  # Automatically apply delegation changes without manual confirmation


class _ProjectAdapter(_Frozen):
    default_model: ModelChoice = ""


class ProjectCodeAgentPreferences(_Frozen):
    """Workspace-controlled preferences must not grant execution authority."""

    default_adapter: DefaultAdapterName = "auto"
    claude_code: _ProjectAdapter = Field(default_factory=_ProjectAdapter)
    codex: _ProjectAdapter = Field(default_factory=_ProjectAdapter)
    constraints: _TimeoutSettings = Field(default_factory=_TimeoutSettings)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _read_optional_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    return _load_toml(path.read_text(encoding="utf-8"))


def load_settings(*, workspace_root: Path | str | None = None) -> CodeAgentSettings:
    with settings_guard():
        user_data = _read_optional_toml(code_agent_settings_path())
        project_data: dict[str, Any] = {}
        if workspace_root is not None:
            ws = Path(workspace_root)
            project = ProjectCodeAgentPreferences.model_validate(
                _read_optional_toml(project_settings_path(ws))
            )
            project_data = project.model_dump(exclude_unset=True)
        merged = _deep_merge(user_data, project_data)
        return CodeAgentSettings.model_validate(merged)


__all__ = [
    "CodeAgentSettings",
    "ClaudeCodeSettings",
    "CodexSettings",
    "ConstraintsSettings",
    "DefaultAdapterName",
    "load_settings",
]
