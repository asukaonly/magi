"""Request-local deadlines for optional, interactive model work."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TypeVar

from anthropic import APITimeoutError as AnthropicTimeout
from openai import APITimeoutError as OpenAITimeout

T = TypeVar("T")


class ModelWaitExpired(asyncio.TimeoutError):
    """No provider call was made before the request deadline."""


@dataclass(slots=True)
class InteractiveModelBudget:
    """Share one monotonic deadline across sequential and concurrent calls."""

    deadline: float
    _queued_seconds: float = 0
    _attempts: int = 0
    _timeouts: int = 0
    _skipped: int = 0
    _failures: int = 0
    _exhausted: bool = False
    closed: bool = False

    def trace(self) -> dict[str, bool | int]:
        """Report cumulative queue time and outcomes without request content."""
        return {
            "queue_ms": round(self._queued_seconds * 1000),
            "attempts": self._attempts,
            "timeouts": self._timeouts,
            "skipped": self._skipped,
            "failures": self._failures,
            "exhausted": self._exhausted,
            "degraded": bool(self._timeouts or self._skipped or self._failures),
        }

    async def run(
        self,
        schedule: Callable[[Callable[[], Awaitable[T]]], Awaitable[T]],
        operation: Callable[[float], Awaitable[T]],
        timeout_seconds: float | None,
    ) -> T:
        """Charge queueing to the shared deadline, not the per-call HTTP timeout."""
        started = time.monotonic()
        admitted = False

        async def dispatch() -> T:
            nonlocal admitted
            now = time.monotonic()
            remaining = self.deadline - now
            if remaining <= 0:
                raise ModelWaitExpired("Interactive model deadline expired in queue")
            self._queued_seconds += now - started
            self._attempts += 1
            admitted = True
            timeout = remaining if timeout_seconds is None else min(timeout_seconds, remaining)
            return await asyncio.wait_for(operation(timeout), timeout)

        try:
            remaining = self.deadline - started
            if remaining <= 0:
                raise ModelWaitExpired("Interactive model deadline exhausted")
            return await asyncio.wait_for(schedule(dispatch), remaining)
        except (asyncio.TimeoutError, OpenAITimeout, AnthropicTimeout) as exc:
            now = time.monotonic()
            if now >= self.deadline:
                self._exhausted = True
            if not admitted:
                self._queued_seconds += now - started
                self._skipped += 1
                raise ModelWaitExpired(
                    "Interactive model deadline expired before admission"
                ) from exc
            self._timeouts += 1
            raise
        except Exception:
            self._failures += 1
            raise


_current: ContextVar[InteractiveModelBudget | None] = ContextVar(
    "interactive_model_budget", default=None
)


def current_model_budget() -> InteractiveModelBudget | None:
    """Ignore inherited contexts after their request has ended."""
    budget = _current.get()
    return budget if budget is not None and not budget.closed else None


@contextmanager
def interactive_model_budget(*, seconds: float = 30.0) -> Iterator[InteractiveModelBudget]:
    """Limit optional plain-chat calls without cancelling the caller's local work."""
    parent = current_model_budget()
    deadline = time.monotonic() + seconds
    budget = InteractiveModelBudget(min(deadline, parent.deadline) if parent else deadline)
    token = _current.set(budget)
    try:
        yield budget
    finally:
        budget.closed = True
        _current.reset(token)
