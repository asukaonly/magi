"""Internal model events scoped to one execution by the run owner."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Literal

StreamEventKind = Literal[
    "text_delta",
    "reasoning_delta",
    "status_update",
    "text_flush",
    "text_reset",
    "tool_call_start",
    "tool_call_args",
    "tool_call_end",
    "usage",
    "error",
    "done",
]


@dataclass(slots=True, frozen=True)
class LLMStreamEvent:
    """A provider or loop event, never a client payload."""

    kind: StreamEventKind
    text: str | None = None
    tool_call_id: str | None = None
    tool_name: str | None = None
    tool_args_delta: str | None = None
    tool_arguments: dict[str, Any] | None = None
    usage: dict[str, int] | None = None
    error_kind: str | None = None
    error_message: str | None = None
    step_label: str | None = None


StreamEventSink = Callable[[LLMStreamEvent], Awaitable[None]]


_STREAM_SINK: ContextVar[StreamEventSink | None] = ContextVar(
    "magi_llm_stream_sink", default=None
)


def get_stream_sink() -> StreamEventSink | None:
    return _STREAM_SINK.get()


async def emit_stream_event(event: LLMStreamEvent) -> None:
    """The publisher handles transport failures. Control signals propagate."""
    sink = get_stream_sink()
    if sink is not None:
        await sink(event)


@asynccontextmanager
async def stream_scope(sink: StreamEventSink | None) -> AsyncIterator[None]:
    """Bind the execution's sink or isolate a nested run from inherited previews."""
    token = _STREAM_SINK.set(sink)
    try:
        yield
    finally:
        _STREAM_SINK.reset(token)
