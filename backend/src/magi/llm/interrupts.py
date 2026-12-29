"""Interrupt provider I/O on cancellation or withdrawal; leave graceful controls at step boundaries."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from ..control.run_control import (
    RetractRequested,
    RunControl,
)
from .streaming_events import LLMStreamEvent, get_stream_sink, stream_scope


__all__ = [
    "pre_poll_run_control",
    "run_interruptible",
    "CancellationRaised",
    "RetractRaised",
]


class CancellationRaised(Exception):
    """Raised when ``CancelToken.is_cancelled()`` returns True during a
    cancellable LLM call."""

    def __init__(self, reason: str | None) -> None:
        super().__init__(f"LLM call cancelled: {reason or '(no reason)'}")
        self.reason = reason


class RetractRaised(Exception):
    """Raised when ``RetractSignal.is_requested()`` is true during a
    cancellable LLM call."""

    def __init__(self, payload: RetractRequested | None) -> None:
        super().__init__(f"LLM call retracted: {payload.reason if payload else 'unknown'}")
        self.payload = payload


_T = TypeVar("_T")


async def pre_poll_run_control(control: RunControl | None) -> None:
    """Withdrawal wins even when both signals arrive during the same poll."""
    if control is None:
        return
    cancelled = not control.retract_signal.is_requested() and await control.cancel_token.is_cancelled()
    if control.retract_signal.is_requested():
        raise RetractRaised(control.retract_signal.payload)
    if cancelled:
        raise CancellationRaised(control.cancel_token.reason)


async def run_interruptible(control: RunControl | None, operation: Callable[[], Awaitable[_T]]) -> _T:
    """Own and drain provider I/O, including waits before the first byte."""
    if control is None:
        return await operation()

    async def dispatch() -> _T:
        await pre_poll_run_control(control)
        sink = get_stream_sink()
        if sink is None:
            return await operation()

        async def guarded_sink(event: LLMStreamEvent) -> None:
            await pre_poll_run_control(control)
            await sink(event)

        async with stream_scope(guarded_sink):
            return await operation()

    call = asyncio.create_task(dispatch())
    stopped = asyncio.create_task(control.abort_token.wait())
    try:
        await asyncio.wait((call, stopped), return_when=asyncio.FIRST_COMPLETED)
        if stopped.done():
            stopped.result()
        await pre_poll_run_control(control)
        return await call
    finally:
        for task in (call, stopped):
            task.cancel()
        await asyncio.gather(call, stopped, return_exceptions=True)
