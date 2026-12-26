"""In-memory access to user-controlled diagnostic logging policy."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from threading import RLock

_POLICY_LOCK = RLock()
_FULL_CONTENT_LOGGING_ENABLED = False
_USAGE_ONLY: ContextVar[str | None] = ContextVar("usage_only_diagnostics", default=None)


@contextmanager
def usage_only_diagnostics(request_kind: str) -> Iterator[None]:
    """Limit one private operation to model accounting, including its nested calls."""
    token = _USAGE_ONLY.set(request_kind)
    try:
        yield
    finally:
        _USAGE_ONLY.reset(token)


def usage_only_request_kind() -> str | None:
    """Return the active private operation label, if any."""
    return _USAGE_ONLY.get()



def set_full_content_logging_enabled(enabled: bool) -> None:
    """Refresh the process-wide content policy after configuration loading."""
    global _FULL_CONTENT_LOGGING_ENABLED
    with _POLICY_LOCK:
        _FULL_CONTENT_LOGGING_ENABLED = bool(enabled)


def full_content_logging_enabled() -> bool:
    """Return the current full-content logging preference without file I/O."""
    with _POLICY_LOCK:
        return _FULL_CONTENT_LOGGING_ENABLED and _USAGE_ONLY.get() is None


__all__ = [
    "full_content_logging_enabled",
    "usage_only_diagnostics",
    "usage_only_request_kind",
    "set_full_content_logging_enabled",
]
