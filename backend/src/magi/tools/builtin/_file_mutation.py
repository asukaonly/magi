"""Versioned publication of workspace file changes and exact readback receipts."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
import tempfile
from threading import Lock
from typing import IO, Any

from magi_plugin_sdk.async_cleanup import finish_cleanup
from magi_plugin_sdk.fs import path_is_link
from magi_plugin_sdk.workspace_cache import EditOp

from magi_plugin_sdk.capability_tools import CapabilityContext
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult
from ._edit_journal import record_edit_after, snapshot_before_edit
from magi_plugin_sdk.file_validation import file_content_digest
from ._read_constraint import file_read_scope, require_prior_read


# Hold the lock only over the final metadata check and namespace operation.
# An inode lock would remain attached to the old file across os.replace.
_PUBLISH_LOCK = Lock()


class FileConflict(ValueError):
    """The requested change is invalid for the current file version."""


class FileReadRequired(FileConflict):
    """The attempted write stopped before staging and needs an inspected revision."""

    def __init__(self, message: str, scope: str | None) -> None:
        super().__init__(message)
        self.scope = scope

    def result(self) -> ToolResult:
        return ToolResult(
            success=False, error=str(self), error_code=ToolErrorCode.FILE_READ_REQUIRED.value,
            metadata={"effect_state": "none", "file_read_scope": self.scope},
        )


@dataclass(frozen=True, slots=True)
class FileRevision:
    path: Path
    source: bytes | None
    identity: tuple[int, ...] | None

    @classmethod
    def capture(
        cls, path: Path, *, context: CapabilityContext, require_read: bool,
        allow_create: bool = False, size_limit: int | None = None,
    ) -> FileRevision:
        path = path.absolute()
        try:
            version = _identity(path)
        except FileNotFoundError:
            if allow_create:
                return cls(path, None, None)
            raise
        if size_limit is not None and version[2] > size_limit:
            raise FileConflict(f"File is larger than {size_limit} bytes")
        if require_read and (denial := require_prior_read(context, str(path))):
            scope = file_read_scope(context, str(path)) if context.workspace else None
            raise FileReadRequired(denial, scope)
        with path.open("rb") as handle:
            source = handle.read(size_limit + 1 if size_limit is not None else -1)
        revision = cls(path, source, version)
        revision.check_current()
        if len(source) != version[2]:
            raise FileConflict("Incomplete file read. Read the file again.")
        return revision

    def check_current(self) -> None:
        try:
            actual = _identity(self.path)
        except FileNotFoundError:
            actual = None
        if actual != self.identity:
            raise FileConflict("File changed concurrently. Read the file again.")


def _identity(path: Path) -> tuple[int, ...]:
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        raise IsADirectoryError(str(path))
    if path_is_link(path, path_stat=info) or not stat.S_ISREG(info.st_mode):
        raise FileConflict("File changes require a regular file, without links")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)


def _stage(output: IO[bytes], path: Path, data: bytes, revision: FileRevision) -> None:
    if output.write(data) != len(data):
        raise OSError("Incomplete staged file write")
    output.flush()
    os.fsync(output.fileno())
    if revision.identity is not None:
        os.chmod(path, stat.S_IMODE(revision.identity[-1]) & 0o777)
        if file_content_digest(revision.path) != hashlib.sha256(revision.source or b"").hexdigest():
            raise FileConflict("File contents changed. Read the file again.")


def _publish(revision: FileRevision, staged: Path) -> None:
    with _PUBLISH_LOCK:
        revision.check_current()
        if revision.source is None:
            # Atomic create-if-absent also protects against other processes.
            os.link(staged, revision.path)
        else:
            os.replace(staged, revision.path)


def rejected(error: str, code: ToolErrorCode = ToolErrorCode.INVALID_PARAMETERS) -> ToolResult:
    return ToolResult(
        success=False, error=error, error_code=code.value, metadata={"effect_state": "none"},
    )


async def publish_change(
    context: CapabilityContext, revision: FileRevision, data: bytes,
    *, op: EditOp | None, details: dict[str, Any],
) -> ToolResult:
    """Publish exactly the planned bytes, then verify their digest before reporting success."""
    path = revision.path
    if revision.source == data:
        return rejected("The requested change leaves the file unchanged.")
    if await context.is_cancelled():
        return rejected("File operation cancelled.", ToolErrorCode.CANCELLED)
    snapshot = None
    if revision.source is not None and op is not None:
        snapshot = await asyncio.to_thread(snapshot_before_edit, context, str(path), revision.source)
    expected = hashlib.sha256(data).hexdigest()
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp")
    staged = Path(handle.name)
    try:
        with handle:
            await finish_cleanup(asyncio.to_thread(_stage, handle.file, staged, data, revision))
        if await context.is_cancelled():
            return rejected("File operation cancelled.", ToolErrorCode.CANCELLED)
        _publish(revision, staged)
    finally:
        await finish_cleanup(asyncio.to_thread(staged.unlink, missing_ok=True))
    actual = await asyncio.to_thread(file_content_digest, path)
    if actual != expected or path.is_symlink():
        return ToolResult(
            success=False, error="File publication could not be verified. Inspect it before any retry.",
            error_code=ToolErrorCode.WRITE_ERROR.value, operation_status="uncertain",
            data={"path": str(path), "readback_verified": False},
        )
    if snapshot is not None and op is not None:
        await finish_cleanup(asyncio.to_thread(record_edit_after, str(path), snapshot, op=op, sha_after=actual))
    return ToolResult(success=True, data={
        **details, "path": str(path), "file_size": len(data), "readback_verified": True,
        "validation_targets": [{"path": str(path.resolve()), "content_sha256": expected}],
    })
