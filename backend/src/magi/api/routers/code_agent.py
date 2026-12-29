"""REST API for the code_agent settings page + delegation control.

Endpoints (under ``/api/code_agent``):

* ``GET  /probe``                          cached or fresh probe of claude_code + codex
* ``POST /rescan``                         force-reprobe both adapters
* ``GET  /settings``                       merged user+project settings
* ``PATCH /settings``                      deep-merge a partial patch into user or project toml
* ``POST /settings/reset``                 delete a project-level toml override
* ``GET  /delegations/{sid}/{did}``        result + last-50 events for a delegation
* ``POST /delegations/{sid}/{did}/cancel`` flip cancel token of a running delegation
* ``POST /delegations/{sid}/{did}/apply``  git apply the diff to the workspace
* ``POST /delegations/{sid}/{did}/discard`` clean up worktree, stamp result.json
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, ValidationError

from magi_plugin_sdk.code_agent_paths import CodeAgentArtifactLocator
from magi_plugin_sdk.storage_models.chat_artifacts import CodeAgentArtifactPathError
from ...core.logger import get_logger
from ...tools.code_agent.apply_diff import apply_delegation, discard_delegation
from ...tools.code_agent.probe import probe_all
from ...tools.code_agent.service import CodeAgentService
from ...tools.code_agent.settings import CodeAgentSettings, load_settings, settings_guard, settings_revision
from ...tools.code_agent.contracts import ProbeResult
from ...tools.code_agent.settings_writer import (
    reset_project_settings,
    write_project_settings,
    write_user_settings,
)


logger = get_logger(__name__)
code_agent_router = APIRouter()


class CodeAgentProbeResults(BaseModel):
    claude_code: ProbeResult
    codex: ProbeResult


class CodeAgentProbeResponse(BaseModel):
    results: CodeAgentProbeResults


class CodeAgentSettingsResponse(BaseModel):
    settings: CodeAgentSettings
    workspace_used: str | None
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


@code_agent_router.get("/probe", response_model=CodeAgentProbeResponse)
def get_probe(force: bool = False) -> dict[str, Any]:
    try:
        results = probe_all(load_settings(), force=force)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Invalid code tool settings") from exc
    return {"results": {name: r.model_dump() for name, r in results.items()}}


@code_agent_router.post("/rescan", response_model=CodeAgentProbeResponse)
def post_rescan() -> dict[str, Any]:
    return get_probe(force=True)


@code_agent_router.get("/settings", response_model=CodeAgentSettingsResponse)
def get_settings(workspace: Optional[str] = None) -> dict[str, Any]:
    workspace_path: Optional[Path] = Path(workspace) if workspace else None
    with settings_guard():
        try:
            s = load_settings(workspace_root=workspace_path)
        except (PermissionError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="Invalid code tool settings") from exc
        return {
            "settings": s.model_dump(),
            "workspace_used": str(workspace_path) if workspace_path else None,
            "revision": settings_revision(workspace_path),
        }


def _require_settings_revision(workspace: str | None, expected: str | None) -> None:
    if not expected:
        raise HTTPException(status_code=428, detail="Code tool settings revision is required")
    try:
        current = settings_revision(workspace)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Invalid code tool settings") from exc
    if expected != current:
        raise HTTPException(status_code=409, detail="Code tool settings changed; reload before saving")


class _PatchSettingsBody(BaseModel):
    level: Literal["user", "project"]
    patch: dict[str, Any] = Field(default_factory=dict)
    workspace: Optional[str] = None
    expected_revision: str | None = None


@code_agent_router.patch("/settings", response_model=CodeAgentSettingsResponse)
def patch_settings(body: _PatchSettingsBody) -> dict[str, Any]:
    if body.level == "project" and not body.workspace:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="level=project requires workspace",
        )
    if not isinstance(body.patch, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="patch must be an object",
        )

    with settings_guard():
        _require_settings_revision(body.workspace, body.expected_revision)
        try:
            if body.level == "user":
                write_user_settings(body.patch)
            else:
                assert body.workspace is not None
                write_project_settings(Path(body.workspace), body.patch)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail="Invalid code agent settings") from exc
        return get_settings(body.workspace)


class _ResetSettingsBody(BaseModel):
    level: Literal["project"]
    workspace: str
    expected_revision: str | None = None


@code_agent_router.post("/settings/reset", response_model=CodeAgentSettingsResponse)
def post_reset(body: _ResetSettingsBody) -> dict[str, Any]:
    with settings_guard():
        _require_settings_revision(body.workspace, body.expected_revision)
        reset_project_settings(Path(body.workspace))
        return get_settings(body.workspace)


# ---------------------------------------------------------------------------
# Delegation control endpoints
# ---------------------------------------------------------------------------

class _WorkspaceBody(BaseModel):
    workspace: str


def _code_agent_locator_or_http(
    *,
    workspace: str,
    session_id: str,
    delegation_id: str,
) -> CodeAgentArtifactLocator:
    try:
        return CodeAgentArtifactLocator(
            workspace_root=Path(workspace).expanduser(),
            session_id=session_id,
            delegation_id=delegation_id,
        )
    except (CodeAgentArtifactPathError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


def _read_events_tail(events_path: Path, limit: int = 50) -> list[dict[str, Any]]:
    if not events_path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out[-limit:]


def _existing_delegation_or_http(
    locator: CodeAgentArtifactLocator,
) -> Path | None:
    try:
        return locator.existing_delegation_dir()
    except CodeAgentArtifactPathError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


def _artifact_file_or_http(
    locator: CodeAgentArtifactLocator,
    filename: str,
) -> Path:
    try:
        return locator.artifact_file(
            filename,
            require_delegation=True,
        )
    except CodeAgentArtifactPathError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


def _artifact_read_error(
    *,
    artifact: str,
    problem: str,
) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=f"delegation {artifact} artifact is {problem}",
    )


def _read_result_artifact_or_http(result_path: Path) -> dict[str, Any]:
    try:
        raw_result = result_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise _artifact_read_error(
            artifact="result",
            problem="unreadable",
        ) from exc
    try:
        result = json.loads(raw_result)
    except json.JSONDecodeError as exc:
        raise _artifact_read_error(
            artifact="result",
            problem="invalid",
        ) from exc
    if not isinstance(result, dict):
        raise _artifact_read_error(
            artifact="result",
            problem="invalid",
        )
    return result


def _read_patch_artifact_or_http(patch_path: Path) -> str:
    try:
        return patch_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise _artifact_read_error(
            artifact="patch",
            problem="unreadable",
        ) from exc


@code_agent_router.get("/delegations/{session_id}/{delegation_id}")
def get_delegation(
    session_id: str, delegation_id: str, workspace: Optional[str] = None,
) -> dict[str, Any]:
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="workspace query parameter is required",
        )
    locator = _code_agent_locator_or_http(
        workspace=workspace,
        session_id=session_id,
        delegation_id=delegation_id,
    )
    delegation_dir = _existing_delegation_or_http(locator)
    if delegation_dir is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"delegation not found: {delegation_id}",
        )
    result_path = _artifact_file_or_http(locator, "result.json")
    result: Optional[dict[str, Any]]
    if result_path.is_file():
        result = _read_result_artifact_or_http(result_path)
    else:
        result = None
    events_path = _artifact_file_or_http(locator, "events.jsonl")
    events_tail = _read_events_tail(events_path, limit=50)
    patch_path = _artifact_file_or_http(locator, "changes.patch")
    diff_text = ""
    if patch_path.is_file():
        diff_text = _read_patch_artifact_or_http(patch_path)
    return {"result": result, "events_tail": events_tail, "diff_text": diff_text}


@code_agent_router.post("/delegations/{session_id}/{delegation_id}/cancel")
def post_cancel(
    session_id: str, delegation_id: str, body: _WorkspaceBody,
) -> dict[str, Any]:
    locator = _code_agent_locator_or_http(
        workspace=body.workspace,
        session_id=session_id,
        delegation_id=delegation_id,
    )
    _existing_delegation_or_http(locator)
    ok = CodeAgentService.cancel(locator.delegation_id)
    return {"ok": ok}


@code_agent_router.post("/delegations/{session_id}/{delegation_id}/apply")
def post_apply(
    session_id: str, delegation_id: str, body: _WorkspaceBody,
) -> dict[str, Any]:
    locator = _code_agent_locator_or_http(
        workspace=body.workspace,
        session_id=session_id,
        delegation_id=delegation_id,
    )
    try:
        outcome = apply_delegation(
            workspace_root=locator.workspace_root,
            session_id=locator.session_id,
            delegation_id=locator.delegation_id,
        )
    except CodeAgentArtifactPathError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return {"outcome": outcome.to_dict()}


@code_agent_router.post("/delegations/{session_id}/{delegation_id}/discard")
def post_discard(
    session_id: str, delegation_id: str, body: _WorkspaceBody,
) -> dict[str, Any]:
    locator = _code_agent_locator_or_http(
        workspace=body.workspace,
        session_id=session_id,
        delegation_id=delegation_id,
    )
    try:
        discard_delegation(
            workspace_root=locator.workspace_root,
            session_id=locator.session_id,
            delegation_id=locator.delegation_id,
        )
    except CodeAgentArtifactPathError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return {"ok": True}


__all__ = ["code_agent_router"]
