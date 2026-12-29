"""Async cancellation signal for long-running agent runs.

The control plane owns the cooperative cancellation protocol for chat,
background tasks and child runs. Consumers import it directly.

Design notes:

* ``is_cancelled`` is ``async`` so implementations may ``await`` on an
  :class:`asyncio.Event`, or perform any
  other coroutine-friendly check without blocking the event loop.
* ``reason`` is best-effort metadata surfaced to callers after
  cancellation (e.g. ``"user_interrupt"``, ``"backend_restart"``).
  It is ``None`` until a cancellation has actually been observed.
* :func:`null_cancel_token` removes the ``None``-check boilerplate from
  the orchestrator: callers that do not care about cancellation pass
  the noop token and the probe always returns ``False``.
"""

from __future__ import annotations

import asyncio
from typing import Protocol, runtime_checkable

__all__ = [
    "CancelToken",
    "CancellationProbe",
    "CancelReason",
    "NullCancelToken",
    "EventCancelToken",
    "null_cancel_token",
]


CancelReason = str


class CancellationProbe(Protocol):
    """Minimal cancellation check at an admission or commit boundary."""

    async def is_cancelled(self) -> bool:  # pragma: no cover - protocol
        """Return ``True`` once cancellation has been requested."""
        ...


@runtime_checkable
class CancelToken(CancellationProbe, Protocol):
    """Cooperative cancellation signal for long-running work."""

    @property
    def reason(self) -> CancelReason | None:  # pragma: no cover - protocol
        """Best-effort label describing *why* cancellation occurred."""
        ...

    async def wait(self) -> None:  # pragma: no cover - protocol
        """Block until cancellation is requested."""
        ...


class NullCancelToken:
    """A token that is never cancelled.

    Use this wherever cancellation is not applicable to avoid sprinkling
    ``if token is not None`` checks through the orchestrator code paths.
    """

    __slots__ = ()

    async def is_cancelled(self) -> bool:
        return False

    @property
    def reason(self) -> CancelReason | None:
        return None

    async def wait(self) -> None:
        await asyncio.Event().wait()


_NULL_CANCEL_TOKEN = NullCancelToken()


def null_cancel_token() -> CancelToken:
    """Return the process-wide noop token singleton."""
    return _NULL_CANCEL_TOKEN


class EventCancelToken:
    """A CancelToken backed by an :class:`asyncio.Event`.

    Suitable for any run where the owning runtime flips an
    event to request cancellation. ``cancel(reason=...)`` records the
    reason and sets the event atomically.
    """

    __slots__ = ("_event", "_reason")

    def __init__(self, event: asyncio.Event | None = None) -> None:
        self._event = event if event is not None else asyncio.Event()
        self._reason: CancelReason | None = None

    async def is_cancelled(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> CancelReason | None:
        return self._reason

    def cancel(self, reason: CancelReason = "cancelled") -> None:
        """Request cancellation. Idempotent — later reasons are ignored."""
        if self._event.is_set():
            return
        self._reason = reason
        self._event.set()

    async def wait(self) -> None:
        """Block until cancellation is requested."""
        await self._event.wait()
