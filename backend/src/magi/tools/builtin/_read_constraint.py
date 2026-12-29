"""Read-before-edit constraint shared by file_read / file_edit / file_write.

The helpers here are intentionally narrow:

* ``record_read_in_session`` - call after a successful ``file_read``. Stores
  a ``ReadRecord`` (path + revision + observed range digest) in the session
  cache so that subsequent edits can verify the file was inspected.
* ``require_prior_read`` - call before any mutation of an existing file.
  Returns a human-readable error string the caller can put on a ``ToolResult``
  when the constraint blocks, or ``None`` when the mutation is allowed.

Without a session there is no session read log. With a session, a missing
or unreadable log cannot prove the current bytes were inspected.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from magi_plugin_sdk.workspace_cache import SessionCache, resolve_session_cache
from ...core.logger import get_logger

logger = get_logger(__name__)


_BLOCK_TEMPLATE = (
    "Refusing to modify {path!r} because it has not been read in this session "
    "(or its content has changed since the last read). Call file_read on this "
    "path first, then retry the edit."
)


def _resolve_session_cache(context: Any) -> SessionCache | None:
    env_vars = getattr(context, "env_vars", None) or {}
    sid = str(env_vars.get("session_id") or "").strip()
    if not sid:
        return None
    workspace = getattr(context, "workspace", None)
    if not workspace:
        return None
    try:
        return resolve_session_cache(workspace, sid)
    except Exception:
        logger.warning("read_constraint.cache_init_failed", exc_info=True)
        return None


def file_read_scope(context: Any, file_path: str) -> str:
    """Identify one session and file without exposing cache records to a provider."""
    session = (getattr(context, "env_vars", None) or {}).get("session_id")
    parts = (str(session), str(Path(context.workspace).resolve()), str(Path(file_path).absolute()))
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def record_read_in_session(
    context: Any, file_path: str, *, offset: int, data: bytes, observed: os.stat_result,
) -> str | None:
    """Return the scope only after the descriptor's revision and bytes were recorded."""
    sc = _resolve_session_cache(context)
    if sc is None:
        return None
    try:
        sc.record_read(file_path, offset=offset, data=data, observed=observed)
        return file_read_scope(context, file_path)
    except (ValueError, OSError):
        logger.debug("read_constraint.record_failed", exc_info=True)
        return None


def require_prior_read(context: Any, file_path: str) -> str | None:
    """Return a block message when the edit must be refused, else ``None``."""
    if not str((getattr(context, "env_vars", None) or {}).get("session_id") or "").strip():
        return None
    sc = _resolve_session_cache(context)
    try:
        if sc is not None and sc.has_read(file_path):
            return None
    except Exception:
        logger.warning("read_constraint.has_read_failed", exc_info=True)
    return _BLOCK_TEMPLATE.format(path=file_path)
