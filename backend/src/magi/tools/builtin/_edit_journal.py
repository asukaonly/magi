"""Snapshot-and-record helper used by mutating file tools.

P0.4 ships rollback by hooking the existing mutating tools (``file_edit``,
overwriting ``file_write``). Each mutation writes the *previous* bytes to a
content-addressed snapshot in the session cache and appends an ``EditRecord``
linking ``path -> snapshot``. The ``file_rollback`` tool walks the records
in reverse to restore.

The helpers here mirror ``_read_constraint`` in their degrade-gracefully
posture: if the session cache is unavailable, missing, or rejects the path,
the mutation still proceeds — auditing is a safety overlay, not a barrier.
"""
from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from magi_plugin_sdk.capability_tools import CapabilityContext

from magi_plugin_sdk.workspace_cache import (
    EditOp,
    SessionCache,
    SnapshotRef,
)

from ._read_constraint import session_cache

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SnapshotContext:
    """Captured state of a file before a mutation."""

    sha256_before: str
    snapshot_ref: SnapshotRef
    session_cache: SessionCache


def _within_workspace(workspace: str, file_path: str) -> bool:
    try:
        Path(file_path).resolve().relative_to(Path(workspace).resolve())
        return True
    except ValueError:
        return False


def snapshot_before_edit(context: CapabilityContext, file_path: str, data: bytes) -> SnapshotContext | None:
    """Store the exact version used to compute the mutation.

    Returns ``None`` when there is no active session, the file does not
    exist, the path is outside the workspace, or any underlying I/O / cache
    operation fails. The mutating tool then proceeds without an audit entry.
    """
    sc = session_cache(context)
    if sc is None:
        return None
    workspace = context.workspace
    if not _within_workspace(workspace, file_path):
        return None
    try:
        ref = sc.write_snapshot(data)
    except Exception:
        logger.warning("edit_journal.snapshot_failed", exc_info=True)
        return None
    return SnapshotContext(
        sha256_before=hashlib.sha256(data).hexdigest(),
        snapshot_ref=ref,
        session_cache=sc,
    )


def record_edit_after(
    file_path: str,
    snapshot: SnapshotContext | None,
    *,
    op: EditOp,
    sha_after: str,
) -> None:
    """Record an ``EditRecord`` after a successful mutation. No-op on failure."""
    if snapshot is None:
        return
    try:
        snapshot.session_cache.record_edit(
            path=file_path,
            op=op,
            sha256_before=snapshot.sha256_before,
            sha256_after=sha_after,
            snapshot_ref=snapshot.snapshot_ref.sha256,
        )
    except Exception:
        logger.warning("edit_journal.record_failed", exc_info=True)
