"""Request-local cumulative durations, including work in child tasks."""
from __future__ import annotations

from collections.abc import Awaitable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter
from typing import TypeVar

_T = TypeVar("_T")
_active: ContextVar[dict[str, float] | None] = ContextVar("operation_timing", default=None)


@contextmanager
def timing_scope() -> Iterator[dict[str, float]]:
    """Share the outer request's accumulator so timeout handlers can report completed work."""
    current = _active.get()
    if current is not None:
        yield current
        return
    durations: dict[str, float] = {}
    token = _active.set(durations)
    try:
        yield durations
    finally:
        _active.reset(token)


async def measure(name: str, operation: Awaitable[_T]) -> _T:
    """Measure a static operation label without recording arguments, output or exceptions."""
    durations = _active.get()
    if durations is None:
        return await operation
    start = perf_counter()
    try:
        return await operation
    finally:
        durations[name] = round(durations.get(name, 0.0) + (perf_counter() - start) * 1000, 3)
