"""Per-tool risk classification rules."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from magi.core.tool_scope import EXTERNAL_SEND_NAMES, runs_project_code
from magi_plugin_sdk.workspace_paths import is_outside_workspace, is_sensitive_user_path

from .classifier_models import ClassificationResult, RiskSignal
from .contracts import RiskLevel


def _classify_shell(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    """Bridge to the shared shell command classifier.

    The classifier lives in the SDK (:mod:`magi_plugin_sdk.command_risk`), a
    downward (allowed) dependency for control. Imported lazily to keep this
    module cheap to load.
    """
    _ = workspace
    from magi_plugin_sdk.command_risk import classify_for_permission
    return classify_for_permission(arguments)


def _classify_powershell(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    """Classify PowerShell with its own conservative command policy."""
    _ = workspace
    from magi_plugin_sdk.command_risk import classify_powershell_for_permission

    return classify_powershell_for_permission(arguments)


def _classify_file_write(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    path = arguments.get("path") or arguments.get("file_path") or ""
    path_text = str(path)
    signals = [RiskSignal(key="fs_write", description="filesystem write")]
    if path_text and is_sensitive_user_path(path_text, workspace):
        signals.append(
            RiskSignal(key="sensitive_user_path", description="writes to user-sensitive path")
        )
        return ClassificationResult(
            level=RiskLevel.DESTRUCTIVE, signals=signals, preview=path_text[:200]
        )
    if path_text and is_outside_workspace(path_text, workspace):
        signals.append(
            RiskSignal(key="outside_workspace", description="writes outside active workspace")
        )
        return ClassificationResult(
            level=RiskLevel.HIGH, signals=signals, preview=path_text[:200]
        )
    return ClassificationResult(
        level=RiskLevel.MEDIUM,
        signals=signals,
        preview=path_text[:200] if path_text else None,
    )


def _classify_file_edit(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    path = arguments.get("path") or arguments.get("file_path") or ""
    path_text = str(path)
    signals = [RiskSignal(key="fs_edit", description="filesystem edit")]
    if path_text and is_sensitive_user_path(path_text, workspace):
        signals.append(
            RiskSignal(key="sensitive_user_path", description="edits user-sensitive path")
        )
        return ClassificationResult(
            level=RiskLevel.DESTRUCTIVE, signals=signals, preview=path_text[:200]
        )
    if path_text and is_outside_workspace(path_text, workspace):
        signals.append(
            RiskSignal(key="outside_workspace", description="edits outside active workspace")
        )
        return ClassificationResult(
            level=RiskLevel.HIGH, signals=signals, preview=path_text[:200]
        )
    return ClassificationResult(
        level=RiskLevel.MEDIUM,
        signals=signals,
        preview=path_text[:200] if path_text else None,
    )


def _classify_web_fetch(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    _ = workspace
    url = arguments.get("url") or arguments.get("uri") or ""
    return ClassificationResult(
        level=RiskLevel.MEDIUM,
        signals=[RiskSignal(key="network_fetch", description="outbound network request")],
        preview=str(url)[:200] if url else None,
    )


def _classify_web_search(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    _ = workspace
    query = arguments.get("query") or ""
    return ClassificationResult(
        level=RiskLevel.LOW,
        signals=[RiskSignal(key="network_search", description="web search")],
        preview=str(query)[:200] if query else None,
    )


def _classify_send_message(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    _ = workspace
    signals = [
        RiskSignal(key="external_side_effect", description="sends a message externally")
    ]
    # The interactive request carries the complete arguments. Surface the
    # actual destination without copying message content into a second field.
    destination = ", ".join(
        f"{name}={arguments[name]!r}"
        for name in ("recipient", "to", "channel_id", "channel", "target", "thread_id")
        if arguments.get(name)
    )
    return ClassificationResult(
        level=RiskLevel.HIGH,
        signals=signals,
        preview=(destination or None) if len(destination) <= 200 else destination[:199] + "…",
    )


def _classify_watch_change(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    """Surface the requested operation and source names without repeating private conditions."""
    action = arguments.get("action")
    fields = arguments.get("fields")
    sources = fields.get("sources") if isinstance(fields, dict) else None
    summary = f"action={action!r}, watch_id={arguments.get('watch_id')!r}"
    if sources:
        summary += f", sources={sources!r}"
    return ClassificationResult(
        level=RiskLevel.HIGH,
        signals=[RiskSignal(key="watch_change", description="changes a standing attention request")],
        preview=summary,
    )


def _classify_image_generation(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    _ = workspace
    prompt = arguments.get("prompt") or ""
    return ClassificationResult(
        level=RiskLevel.HIGH,
        signals=[
            RiskSignal(
                key="provider_generation",
                description="external image generation request",
            ),
            RiskSignal(key="fs_write", description="writes generated image artifacts"),
        ],
        preview=str(prompt)[:200] if prompt else None,
    )


def _classify_file_read(
    arguments: dict[str, Any], *, workspace: str | None = None
) -> ClassificationResult:
    path = arguments.get("path") or arguments.get("file_path") or ""
    path_text = str(path)
    signals = [RiskSignal(key="fs_read", description="filesystem read")]

    if is_sensitive_user_path(path_text, workspace):
        signals.append(
            RiskSignal(key="sensitive_user_path", description="reads user-sensitive path")
        )
        return ClassificationResult(
            level=RiskLevel.DESTRUCTIVE,
            signals=signals,
            preview=path_text[:200] if path_text else None,
        )

    if is_outside_workspace(path_text, workspace):
        signals.append(
            RiskSignal(key="outside_workspace", description="reads outside active workspace")
        )
        return ClassificationResult(
            level=RiskLevel.HIGH,
            signals=signals,
            preview=path_text[:200] if path_text else None,
        )

    return ClassificationResult(
        level=RiskLevel.LOW,
        signals=signals,
        preview=path_text[:200] if path_text else None,
    )


def _classify_verify(
    arguments: dict[str, Any], *, workspace: str | None = None,
) -> ClassificationResult:
    if not runs_project_code("verify", arguments):
        return ClassificationResult(level=RiskLevel.LOW, signals=[], preview=None)
    return ClassificationResult(
        level=RiskLevel.DESTRUCTIVE,
        signals=[RiskSignal(key="project_code", description="loads executable project dependencies")],
        preview=f"Execute the workspace TypeScript compiler with host access in {workspace}",
    )


RULES: dict[str, Callable[..., ClassificationResult]] = {
    "bash": _classify_shell,
    "powershell": _classify_powershell,
    "shell": _classify_shell,
    "execute_command": _classify_shell,
    "run_command": _classify_shell,
    "verify": _classify_verify,
    "file_write": _classify_file_write,
    "write_file": _classify_file_write,
    "file_edit": _classify_file_edit,
    "edit_file": _classify_file_edit,
    "apply_patch": _classify_file_edit,
    "str_replace_editor": _classify_file_edit,
    "file_read": _classify_file_read,
    "read_file": _classify_file_read,
    "web-fetch": _classify_web_fetch,
    "web_fetch": _classify_web_fetch,
    "fetch_url": _classify_web_fetch,
    "http_request": _classify_web_fetch,
    "web-search": _classify_web_search,
    "web_search": _classify_web_search,
    "search_web": _classify_web_search,
    "attention_watch_update": _classify_watch_change,
    **dict.fromkeys(EXTERNAL_SEND_NAMES, _classify_send_message),
    "image-generation": _classify_image_generation,
    "image_generation": _classify_image_generation,
}

def classify_external_send(arguments: dict[str, Any]) -> ClassificationResult:
    return _classify_send_message(arguments)


__all__ = ["RULES", "classify_external_send"]
