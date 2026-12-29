"""Monotonic deadlines inherited by nested async operations."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TypeVar

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class Deadline:
    """The earliest active limit. Cleanup and terminal persistence run outside the timed body."""

    source: str
    expires_at: float

    @classmethod
    def after(cls, seconds: float, *, source: str) -> Deadline:
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Deadline must be positive and finite")
        proposed = time.monotonic() + seconds
        parent = _deadline.get()
        if parent is not None and parent.expires_at <= proposed:
            return parent
        return cls(source, proposed)

    def remaining(self) -> float:
        seconds = self.expires_at - time.monotonic()
        if seconds <= 0:
            raise asyncio.TimeoutError(f"{self.source} deadline expired")
        return seconds

    def remaining_ms(self) -> int:
        """Return a nonnegative diagnostic even during expiry cleanup."""
        return max(0, int((self.expires_at - time.monotonic()) * 1000))

    async def run(self, operation: Callable[[], Awaitable[_T]]) -> _T:
        """Prevent late work, including a nominal success after cancellation was suppressed."""
        parent = _deadline.get()
        bound = parent if parent is not None and parent.expires_at <= self.expires_at else self
        duration = bound.remaining()
        token = _deadline.set(bound)
        try:
            result = await asyncio.wait_for(operation(), timeout=duration)
            bound.remaining()
            return result
        finally:
            _deadline.reset(token)


_deadline: ContextVar[Deadline | None] = ContextVar("execution_deadline", default=None)


def current_deadline() -> Deadline | None:
    """Return the outer bound for diagnostics and transport admission."""
    return _deadline.get()


def remaining_seconds(timeout: float | None = None) -> float | None:
    """Bound a relative timeout by the enclosing operation at the actual dispatch point."""
    deadline = _deadline.get()
    if deadline is None:
        return timeout
    left = deadline.remaining()
    return min(timeout, left) if timeout is not None else left
