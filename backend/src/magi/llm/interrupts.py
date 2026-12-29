"""Interrupt provider I/O on cancellation or withdrawal; leave graceful controls at step boundaries."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from ..control.run_control import RunControl, pre_poll_run_control
from .streaming_events import LLMStreamEvent, get_stream_sink, stream_scope


__all__ = ["run_interruptible"]


_T = TypeVar("_T")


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
