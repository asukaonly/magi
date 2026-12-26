"""Interrupt provider I/O on cancellation or withdrawal; leave graceful controls at step boundaries."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, AsyncIterator, TypeVar

from ..control.run_control import (
    RetractRequested,
    RunControl,
)
from .provider_bridge import LLMProviderBridge, _coerce_thinking_depth
from .streaming_events import LLMStreamEvent, get_stream_sink, stream_scope


__all__ = [
    "pre_poll_run_control",
    "run_interruptible",
    "CancellableLLMClient",
    "CancellationRaised",
    "RetractRaised",
    "LLMCallResult",
]


@dataclass(slots=True, frozen=True)
class LLMCallResult:
    """Result of a non-streaming LLM call via CancellableLLMClient."""

    content: str
    metadata: dict[str, Any]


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


class CancellableLLMClient:
    """Thin wrapper over LLMProviderBridge that respects RunControl.

    Construct one per provider bridge; the bundle is supplied per call.
    """

    __slots__ = ("_bridge",)

    def __init__(self, bridge: LLMProviderBridge) -> None:
        self._bridge = bridge

    async def call(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        control: RunControl,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        disable_thinking: bool = True,
        thinking_depth: Any | None = None,
        json_mode: bool = False,
        timeout_seconds: float | None = None,
        event_context: dict[str, Any] | None = None,
        **extra: Any,
    ) -> LLMCallResult:
        """Run a non-streaming call under the caller’s control."""

        kwargs: dict[str, Any] = {
            "system_prompt": system_prompt,
            "messages": messages,
            "temperature": temperature,
            "disable_thinking": disable_thinking,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if thinking_depth is not None:
            kwargs["thinking_depth"] = thinking_depth
        if json_mode:
            kwargs["json_mode"] = json_mode
        if timeout_seconds is not None:
            kwargs["timeout_seconds"] = timeout_seconds
        if event_context is not None:
            kwargs["event_context"] = event_context
        kwargs.update(extra)

        provider_response = await run_interruptible(control, lambda: self._bridge.chat_response(**kwargs))
        return LLMCallResult(
            content=getattr(provider_response, "content", "") or "",
            metadata=dict(getattr(provider_response, "metadata", {}) or {}),
        )

    async def stream(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        control: RunControl,
        max_tokens: int | None = None,
        temperature: float = 0.7,
        disable_thinking: bool = True,
        thinking_depth: Any | None = None,
        json_mode: bool = False,
        timeout_seconds: float | None = None,
        event_context: dict[str, Any] | None = None,
        **extra: Any,
    ) -> AsyncIterator[LLMStreamEvent]:
        """Keep the stream in one task so its context managers also close in that task."""
        # chat_response_stream does NOT accept disable_thinking; resolve to
        # thinking_depth here so we never forward an unknown kwarg.
        resolved_thinking = _coerce_thinking_depth(thinking_depth, disable_thinking)

        kwargs: dict[str, Any] = {
            "system_prompt": system_prompt,
            "messages": messages,
            "temperature": temperature,
            "thinking_depth": resolved_thinking,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if json_mode:
            kwargs["json_mode"] = json_mode
        if timeout_seconds is not None:
            kwargs["timeout_seconds"] = timeout_seconds
        if event_context is not None:
            kwargs["event_context"] = event_context
        kwargs.update(extra)

        events: asyncio.Queue[LLMStreamEvent] = asyncio.Queue(maxsize=1)

        async def produce() -> None:
            async for event in self._bridge.chat_response_stream(**kwargs):
                await events.put(event)

        producer = asyncio.create_task(run_interruptible(control, produce))
        read: asyncio.Task[LLMStreamEvent] | None = None
        try:
            while True:
                read = asyncio.create_task(events.get())
                await asyncio.wait((read, producer), return_when=asyncio.FIRST_COMPLETED)
                await pre_poll_run_control(control)
                if read.done():
                    yield read.result()
                else:
                    await producer
                    if events.empty():
                        break
                    yield await read
        finally:
            tasks: list[asyncio.Task[object]] = [producer] if read is None else [producer, read]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
