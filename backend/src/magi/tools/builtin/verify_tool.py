"""verify - run file-type-aware sanity checks and record results."""
from __future__ import annotations

import asyncio

from dataclasses import replace
from pathlib import Path
from typing import Any, Dict

from magi_plugin_sdk.workspace_cache import resolve_session_cache
from magi_plugin_sdk.fs import append_jsonl
from ...core.logger import get_logger
from ...utils.workspace_access import is_sensitive_user_path
from ..schema import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolExecutionContext,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from ._file_validation import file_content_digest
from ._verifiers import VerifyOutcome, verify_file, verify_typescript_projects

logger = get_logger(__name__)


class VerifyTool(Tool):
    """Run a fast type-aware check against one or more files."""

    MODE_PATHS = "paths"
    MODE_CHANGED = "changed"
    MODE_PROJECT = "project"
    _MODES = (MODE_PATHS, MODE_CHANGED, MODE_PROJECT)

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="verify",
            description=(
                "Run a file or project sanity check (compile / parse / "
                "typecheck), or read back plain documents and confirm their content identity. "
                "YAML and CSV receive format checks; Markdown and plain text receive "
                "readback checks. TypeScript and JSX require mode=project with explicit paths. "
                "That mode executes the workspace compiler with host access after user approval. "
                "Other modes never load project code. Use after a file_edit or "
                "file_write to confirm the saved content and applicable syntax before "
                "claiming the task is done. mode=changed verifies every file "
                "edited in this session; mode=paths verifies an explicit list. "
                "For intentional deletion, use mode=paths with expected_state=absent."
            ),
            category="file",
            version="1.0.0",
            author="Magi Team",
            parameters=self._schema_parameters(),
            timeout=180,
            retry_on_failure=False,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["file", "verify"],
            metadata=self._schema_metadata(),
        )

    def _schema_parameters(self) -> list[ToolParameter]:
        return [
            ToolParameter(
                name="mode",
                type=ParameterType.STRING,
                description="changed or paths for static checks, project for executing the local compiler",
                required=False,
                default="changed",
                enum=list(VerifyTool._MODES),
            ),
            ToolParameter(
                name="paths",
                type=ParameterType.ARRAY,
                array_item_type=ParameterType.STRING,
                description="Files to verify. Required for paths and project modes.",
                required=False,
            ),
            ToolParameter(
                name="expected_state",
                type=ParameterType.STRING,
                description="Expected final file state. absent requires explicit mode=paths and checks deletion.",
                required=False,
                default="present",
                enum=["present", "absent"],
            ),
            ToolParameter(
                name="timeout_s",
                type=ParameterType.INTEGER,
                description="Timeout per check batch in seconds. Default 30.",
                required=False,
                default=30,
                min_value=1,
                max_value=120,
            ),
        ]

    @staticmethod
    def _schema_metadata() -> dict[str, Any]:
        return {
            "task_intents": ["verify_change"],
            "domains": ["codebase", "config"],
            "operations": ["verify"],
            "requires_known_target": False,
            "cost": "medium",
            "tool_hint": (
                "Call after editing source files to confirm the change still "
                "compiles. Default mode=changed picks up everything you edited "
                "this session via file_edit / file_write."
            ),
        }

    async def execute(
        self,
        parameters: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        mode = str(parameters.get("mode") or "changed")
        timeout_s = int(parameters.get("timeout_s", 30))
        expected_state = str(parameters.get("expected_state") or "present")

        if expected_state not in {"present", "absent"} or (expected_state == "absent" and mode != self.MODE_PATHS):
            return ToolResult(
                success=False,
                error="expected_state=absent requires mode=paths; expected_state must be present or absent",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )

        if mode not in self._MODES:
            return ToolResult(
                success=False,
                error=f"Unknown mode {mode!r}; must be one of {self._MODES}",
                error_code=ToolErrorCode.INVALID_MODE.value,
            )

        if mode == self.MODE_PROJECT and (
            context.execution_preset != "chat" or not context.consume_confirmation("verify", parameters)
        ):
            return ToolResult(
                success=False, error_code=ToolErrorCode.POLICY_BLOCKED.value,
                error="Running a workspace compiler requires a fresh, interactive user approval.",
            )
        sid = str((context.env_vars or {}).get("session_id") or "").strip()
        sc = self._resolve_cache(context, sid)
        paths_result = await asyncio.to_thread(self._resolve_verify_paths, mode=mode, parameters=parameters, sc=sc)
        if isinstance(paths_result, ToolResult):
            return paths_result
        workspace_root = await asyncio.to_thread(Path(context.workspace).resolve)
        outcomes = await self._verify_paths(
            paths=paths_result,
            workspace_root=workspace_root,
            timeout_s=timeout_s,
            expected_state=expected_state,
            project_approved=mode == self.MODE_PROJECT,
        )
        await asyncio.to_thread(self._append_verify_log, sc=sc, outcomes=outcomes)
        return ToolResult(
            success=True,
            data={
                "mode": mode,
                "results": [o.to_dict() for o in outcomes],
                "summary": self._summary(outcomes),
                "validation_status": (
                    "checked" if any(o.status in {"pass", "fail"} for o in outcomes) else "inconclusive"
                ),
            },
        )

    def _resolve_verify_paths(
        self,
        *,
        mode: str,
        parameters: Dict[str, Any],
        sc: Any,
    ) -> list[str] | ToolResult:
        if mode in {self.MODE_PATHS, self.MODE_PROJECT}:
            paths_param = parameters.get("paths")
            if not isinstance(paths_param, list) or not paths_param:
                return ToolResult(
                    success=False,
                    error="mode=paths requires a non-empty paths list",
                    error_code=ToolErrorCode.MISSING_PATH.value,
                )
            return [str(p) for p in paths_param]
        return self._collect_changed_paths(sc) if sc is not None else []

    async def _verify_paths(
        self,
        *,
        paths: list[str],
        workspace_root: Path,
        timeout_s: int,
        expected_state: str = "present",
        project_approved: bool = False,
    ) -> list[VerifyOutcome]:
        outcomes: list[VerifyOutcome] = []
        if expected_state == "absent":
            return await asyncio.to_thread(self._verify_absent_paths, paths, workspace_root)
        resolved, project_digests = await asyncio.to_thread(self._prepare_present_paths, paths, workspace_root)
        project_paths = list(project_digests)
        if project_approved and project_paths:
            project_results = await verify_typescript_projects(
                project_paths, workspace_root=workspace_root, timeout_s=timeout_s,
            )
        else:
            project_results = [
                VerifyOutcome(
                    path=str(path), verifier="(none)", status="skipped", exit_code=-1, stdout="", stderr="",
                    reason="Use mode=project with explicit paths and user approval for TypeScript or JSX.",
                    duration_ms=0,
                )
                for path in project_paths
            ]
        projects = dict(zip(project_paths, project_results, strict=True))
        for raw, absolute in resolved:
            if absolute is None:
                outcomes.append(self._outside_workspace_outcome(raw))
                continue
            before_digest = project_digests.get(absolute) if absolute in projects else await asyncio.to_thread(file_content_digest, absolute)
            outcome = projects.get(absolute)
            if outcome is None:
                outcome = await verify_file(absolute, timeout_s=timeout_s)
            after_digest = await asyncio.to_thread(file_content_digest, absolute)
            if before_digest is None or before_digest != after_digest:
                if outcome.status == "pass":
                    outcome = replace(
                        outcome,
                        status="skipped",
                        reason="File content changed or could not be identified during verification",
                    )
            else:
                outcome = replace(outcome, content_sha256=after_digest)
            outcomes.append(outcome)
        return outcomes

    def _verify_absent_paths(self, paths: list[str], workspace_root: Path) -> list[VerifyOutcome]:
        outcomes: list[VerifyOutcome] = []
        for raw in paths:
            # Resolve the parent only so a dangling symlink still counts as present.
            candidate = Path(raw)
            candidate = candidate if candidate.is_absolute() else workspace_root / candidate
            absolute = candidate.parent.resolve() / candidate.name
            if not absolute.is_relative_to(workspace_root):
                outcomes.append(self._outside_workspace_outcome(raw))
                continue
            status, reason = "fail", "Path still exists"
            try:
                absolute.lstat()
            except FileNotFoundError:
                status, reason = "pass", None
            except OSError as exc:
                status, reason = "skipped", f"Cannot determine path state: {exc}"
            outcomes.append(VerifyOutcome(
                path=str(absolute), verifier="filesystem.absence", status=status,
                exit_code=0 if status == "pass" else 1, stdout="", stderr="",
                reason=reason, duration_ms=0, check_kind="absence", expected_state="absent",
            ))
        return outcomes

    def _prepare_present_paths(
        self, paths: list[str], workspace_root: Path,
    ) -> tuple[list[tuple[str, Path | None]], dict[Path, str | None]]:
        resolved = [(raw, self._resolve_absolute(raw, workspace_root)) for raw in paths]
        project_paths = list(dict.fromkeys(
            absolute for _, absolute in resolved
            if absolute is not None and absolute.is_file() and absolute.suffix.lower() in {".ts", ".tsx", ".jsx"}
        ))
        project_digests = {path: file_content_digest(path) for path in project_paths}
        return resolved, project_digests

    @staticmethod
    def _outside_workspace_outcome(raw: str) -> VerifyOutcome:
        return VerifyOutcome(
            path=raw,
            verifier="(none)",
            status="skipped",
            exit_code=-1,
            stdout="",
            stderr="",
            reason="path is outside workspace",
            duration_ms=0,
        )

    @staticmethod
    def _append_verify_log(*, sc: Any, outcomes: list[VerifyOutcome]) -> None:
        if sc is None:
            return
        log_path = sc.session_dir / "verify.jsonl"
        for outcome in outcomes:
            try:
                append_jsonl(log_path, outcome.to_dict())
            except Exception:
                logger.debug("verify.log_append_failed", exc_info=True)

    @staticmethod
    def _summary(outcomes: list[VerifyOutcome]) -> dict[str, int]:
        return {
            "pass": sum(1 for o in outcomes if o.status == "pass"),
            "fail": sum(1 for o in outcomes if o.status == "fail"),
            "skipped": sum(1 for o in outcomes if o.status == "skipped"),
            "timeout": sum(1 for o in outcomes if o.status == "timeout"),
        }

    @staticmethod
    def _resolve_cache(context: ToolExecutionContext, sid: str):
        if not sid or not getattr(context, "workspace", None):
            return None
        try:
            return resolve_session_cache(context.workspace, sid)
        except Exception:
            logger.warning("verify.cache_init_failed", exc_info=True)
            return None

    @staticmethod
    def _collect_changed_paths(sc) -> list[str]:
        seen: set[str] = set()
        ordered: list[str] = []
        for rec in sc.iter_edits():
            if rec.path not in seen:
                seen.add(rec.path)
                ordered.append(str(sc.root.workspace_root / rec.path))
        return ordered

    @staticmethod
    def _resolve_absolute(raw: str, workspace_root: Path) -> Path | None:
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = workspace_root / candidate
        try:
            resolved = candidate.resolve()
        except Exception:
            return None
        try:
            resolved.relative_to(workspace_root)
        except ValueError:
            return None
        if is_sensitive_user_path(str(resolved), str(workspace_root)):
            return None
        return resolved


__all__ = ["VerifyTool"]
