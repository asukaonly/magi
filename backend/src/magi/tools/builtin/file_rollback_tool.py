"""file_rollback - undo recent file_edit / file_write mutations."""
from __future__ import annotations

import asyncio
import hashlib
from typing import Any, Dict

from magi_plugin_sdk.workspace_cache import (
    EditRecord,
    SessionCache,
    SnapshotRef,
    resolve_session_cache,
)
from ...core.logger import get_logger
from ..schema import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolExecutionContext,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from ._file_mutation import FileRevision, publish_change

logger = get_logger(__name__)


class FileRollbackTool(Tool):
    """Restore prior file content recorded by ``file_edit`` / ``file_write``."""

    MODE_LAST = "last"
    MODE_ALL = "all"
    MODE_PATH = "path"
    _MODES = (MODE_LAST, MODE_ALL, MODE_PATH)

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="file_rollback",
            description=(
                "Undo recent file mutations recorded by file_edit and "
                "file_write. mode=last undoes the most recent edit; "
                "mode=all undoes every edit in this session in reverse "
                "order; mode=path undoes the most recent edit for a given "
                "path. Pass dry_run=true to preview without changing disk."
            ),
            category="file",
            version="1.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="mode",
                    type=ParameterType.STRING,
                    description="One of: last, all, path",
                    required=False,
                    default="last",
                    enum=list(FileRollbackTool._MODES),
                ),
                ToolParameter(
                    name="path",
                    type=ParameterType.STRING,
                    description="File path to roll back. Required when mode=path.",
                    required=False,
                ),
                ToolParameter(
                    name="dry_run",
                    type=ParameterType.BOOLEAN,
                    description="If true, report what would be restored without changing disk.",
                    required=False,
                    default=False,
                ),
            ],
            timeout=10,
            retry_on_failure=False,
            dangerous=True,
            effect_class="local_write",
            effect_replay_policy="reconcilable",
            tags=["file", "rollback"],
            metadata={
                "task_intents": ["recover_state"],
                "domains": ["codebase", "config"],
                "operations": ["restore"],
                "requires_known_target": False,
                "cost": "low",
                "tool_hint": (
                    "Use after a file_edit or file_write that produced an "
                    "unwanted change. Default mode=last is enough for a "
                    "simple undo; pass mode=path with the original path "
                    "to undo a specific file's last edit while leaving "
                    "others intact."
                ),
            },
        )

    async def execute(
        self,
        parameters: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        mode = str(parameters.get("mode") or "last").strip()
        path_param = parameters.get("path")
        dry_run = bool(parameters.get("dry_run", False))

        if mode not in self._MODES:
            return ToolResult(
                success=False,
                error=f"Unknown mode {mode!r}; must be one of {self._MODES}",
                error_code=ToolErrorCode.INVALID_MODE.value,
            )

        sid = str((context.env_vars or {}).get("session_id") or "").strip()
        if not sid:
            return ToolResult(
                success=False,
                error="file_rollback requires an active session",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )

        if mode == self.MODE_PATH and not path_param:
            return ToolResult(
                success=False,
                error="mode=path requires the path parameter",
                error_code=ToolErrorCode.MISSING_PATH.value,
            )

        try:
            sc = resolve_session_cache(context.workspace, sid)
        except Exception as exc:
            logger.warning("file_rollback.cache_init_failed", exc_info=True)
            return ToolResult(
                success=False,
                error=f"Failed to open session cache: {exc}",
                error_code=ToolErrorCode.EXECUTION_ERROR.value,
            )

        edits = list(sc.iter_edits())
        targets = self._select_targets(edits, mode, path_param, sc)

        restored: list[dict[str, Any]] = []
        for rec in targets:
            entry = await self._restore_one(sc, rec, context, dry_run=dry_run)
            restored.append(entry)
            if not entry["ok"] and not dry_run:
                break

        failed = next((entry for entry in restored if not entry["ok"]), None)
        uncertain = bool(failed and failed.get("uncertain"))
        changed = not dry_run and any(entry["ok"] for entry in restored)
        return ToolResult(
            success=failed is None,
            error=failed.get("error") if failed else None,
            error_code=ToolErrorCode.WRITE_ERROR.value if failed else None,
            operation_status="uncertain" if uncertain else None,
            metadata={"effect_state": "committed" if changed else "none"},
            data={
                "mode": mode,
                "dry_run": dry_run,
                "restored": restored,
                "validation_targets": (
                    [
                        {"path": str(sc.root.workspace_root / path), "content_sha256": digest}
                        for path, digest in {
                            row["path"]: row["restored_sha256"] for row in restored if row["ok"]
                        }.items()
                    ]
                    if not dry_run else []
                ),
                "results": (
                    [{
                        "path": str(sc.root.workspace_root / path),
                        "verifier": "snapshot.restore",
                        "check_kind": "restoration",
                        "status": "pass" if entry["ok"] else "fail",
                        "content_sha256": entry.get("restored_sha256"),
                    } for path, entry in {entry["path"]: entry for entry in restored}.items()]
                    if not dry_run else []
                ),
            },
        )

    def _select_targets(
        self,
        edits: list[EditRecord],
        mode: str,
        path_param: Any,
        sc: SessionCache,
    ) -> list[EditRecord]:
        if not edits:
            return []
        if mode == self.MODE_LAST:
            return [edits[-1]]
        if mode == self.MODE_ALL:
            return list(reversed(edits))
        if mode == self.MODE_PATH:
            try:
                rel = self._relative_to_workspace(sc, str(path_param))
            except ValueError:
                return []
            for rec in reversed(edits):
                if rec.path == rel:
                    return [rec]
            return []
        return []

    @staticmethod
    def _relative_to_workspace(sc: SessionCache, file_path: str) -> str:
        return (
            (sc.root.workspace_root / file_path).resolve().relative_to(sc.root.workspace_root.resolve()).as_posix()
        )

    async def _restore_one(
        self, sc: SessionCache, rec: EditRecord, context: ToolExecutionContext, *, dry_run: bool,
    ) -> dict[str, Any]:
        absolute = sc.root.workspace_root / rec.path
        details = {"path": rec.path, "before_op": rec.op}
        try:
            absolute.resolve().relative_to(sc.root.workspace_root.resolve())
            data = await asyncio.to_thread(sc.read_snapshot, SnapshotRef(sha256=rec.snapshot_ref))
            if rec.snapshot_ref != rec.sha256_before:
                raise ValueError("Snapshot does not match the recorded source version")
            if dry_run:
                return {**details, "ok": True, "would_restore_bytes": len(data)}
            revision = await asyncio.to_thread(
                FileRevision.capture, absolute, context=context, require_read=False,
            )
            if hashlib.sha256(revision.source or b"").hexdigest() != rec.sha256_after:
                raise ValueError("File changed after the recorded edit. Inspect it before restoring.")
            restored = await publish_change(
                context, revision, data, op="replace" if rec.op == "replace" else "write", details={},
            )
            if not restored.success:
                return {
                    **details, "ok": False, "error": restored.error,
                    "uncertain": restored.operation_status == "uncertain",
                }
        except Exception as exc:
            logger.warning("file_rollback.restore_failed", exc_info=True)
            return {**details, "ok": False, "error": str(exc)}
        return {
            **details, "ok": True, "restored_bytes": len(data), "restored_sha256": rec.sha256_before,
        }
