"""File-scan guardrails for parent and child agent execution."""

from __future__ import annotations

import os
from typing import Any

from magi_plugin_sdk.tools import ToolErrorCode

from magi.core.tool_scope import runs_project_code
from magi.utils.runtime import get_default_chat_workspace_path
from magi.utils.workspace_access import SCOPED_TOOLS, WorkspaceViolation, workspace_error

from ..context_fingerprint import stable_hash


class FunctionCallingGuardrailsMixin:
    """Keep file scans scoped and bound child-agent breadth."""

    _EXPLORE_EXCLUDE_PATTERNS = [
        "node_modules",
        "dist",
        "build",
        ".git",
        ".venv",
        "__pycache__",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "poetry.lock",
        "Pipfile.lock",
        "uv.lock",
        "bun.lockb",
    ]

    @staticmethod
    def _tool_call_fingerprint(tool_name: str, arguments: dict[str, Any]) -> str:
        """Return a stable identity for blocking unchanged failed retries."""
        fingerprint: str = stable_hash([tool_name, arguments])
        return fingerprint

    def _apply_execution_guardrails(
        self,
        execution_preset: str,
        tool_name: str,
        arguments: dict[str, Any],
        execution_workspace: str | None = None,
    ) -> dict[str, Any] | WorkspaceViolation:
        """Apply workspace scope and bounded child-scan rules."""
        if execution_preset != "chat" and runs_project_code(tool_name, arguments):
            return WorkspaceViolation(
                ToolErrorCode.POLICY_BLOCKED, "Project compiler execution requires an interactive run.",
            )
        safe_args = dict(arguments)
        if tool_name in SCOPED_TOOLS:
            workspace_root = self._resolve_execution_workspace(execution_workspace)
            denied = workspace_error(tool_name, safe_args, workspace_root)
            if denied:
                return denied

        if not execution_preset.startswith("child_"):
            return safe_args

        scan_label = execution_preset.removeprefix("child_").replace("_", " ").title()
        if tool_name == "glob":
            pattern = str(safe_args.get("pattern", "")).strip()
            if not pattern:
                return WorkspaceViolation(
                    ToolErrorCode.INVALID_PARAMETERS, f"{scan_label} child guardrail: glob pattern is required.",
                )
            if pattern in {"*", "**/*", "**"}:
                safe_args["pattern"] = "*"
                safe_args["recursive"] = False
            if "recursive" not in safe_args:
                safe_args["recursive"] = "**" in pattern
            if self._is_workspace_root_path(safe_args.get("path", "."), execution_workspace):
                safe_args["recursive"] = False
                if safe_args.get("pattern") in {"", "*", "**/*", "**"}:
                    safe_args["pattern"] = "*"
            safe_args["max_results"] = self._bounded_max_results(
                safe_args.get("max_results"),
                cap=200,
            )
            safe_args["exclude"] = self._merge_exclude_patterns(
                safe_args.get("exclude"), target_pattern=pattern, scan_path=safe_args.get("path")
            )
            return safe_args

        if tool_name == "grep":
            file_glob = str(safe_args.get("glob", "*")).strip()
            path_value = str(safe_args.get("path", ".")).strip()
            if file_glob in {"*", "**/*", "**"} and self._is_workspace_root_path(
                path_value, execution_workspace
            ):
                return WorkspaceViolation(
                    ToolErrorCode.INVALID_PARAMETERS,
                    f"{scan_label} child guardrail: root-wide grep is blocked. "
                    "Specify a subdirectory or a narrower file pattern.",
                )
            if "recursive" not in safe_args:
                safe_args["recursive"] = "**" in file_glob
            safe_args["max_results"] = self._bounded_max_results(
                safe_args.get("max_results"),
                cap=200,
            )
            safe_args["exclude"] = self._merge_exclude_patterns(
                safe_args.get("exclude"), target_pattern=file_glob, scan_path=path_value
            )
            return safe_args

        return safe_args

    def _is_workspace_root_path(self, path_value: Any, execution_workspace: str | None) -> bool:
        """Return True when the requested path resolves to the active workspace root."""
        raw_path = "." if path_value is None else str(path_value).strip()
        if raw_path in {"", ".", "./"}:
            return True

        workspace_root = self._resolve_execution_workspace(execution_workspace)
        candidate_path = self._resolve_scan_root_path(raw_path, execution_workspace)
        return candidate_path == workspace_root

    def _resolve_scan_root_path(self, path_value: Any, execution_workspace: str | None) -> str:
        """Resolve the effective root path for glob/grep style scans."""
        workspace_root = self._resolve_execution_workspace(execution_workspace)
        raw_path = "." if path_value is None else str(path_value).strip()
        if raw_path in {"", ".", "./"}:
            return workspace_root

        expanded = os.path.expandvars(os.path.expanduser(raw_path))
        if os.path.isabs(expanded):
            return os.path.realpath(expanded)
        return os.path.realpath(os.path.join(workspace_root, expanded))

    def _resolve_execution_workspace(self, execution_workspace: str | None) -> str:
        raw_workspace = (
            str(execution_workspace or "").strip() or get_default_chat_workspace_path()
        )
        return os.path.realpath(os.path.expandvars(os.path.expanduser(raw_workspace)))

    @staticmethod
    def _bounded_max_results(value: Any, cap: int) -> int:
        """Parse max_results and keep it within [1, cap]."""
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = cap
        return max(1, min(parsed, cap))

    def _merge_exclude_patterns(
        self, extra: Any, *, target_pattern: str, scan_path: Any
    ) -> list[str]:
        """Use scan defaults only when the caller has not selected exclusions."""
        if isinstance(extra, list):
            merged: list[str] = []
            for item in extra:
                value = str(item).strip()
                if value and value not in merged:
                    merged.append(value)
            return merged

        # A literal path component is an explicit target, even inside a glob.
        targets = set(target_pattern.replace("\\", "/").split("/"))
        targets.update(str(scan_path or "").replace("\\", "/").split("/"))
        return [pattern for pattern in self._EXPLORE_EXCLUDE_PATTERNS if pattern not in targets]
