"""Immutable event trace context and operation-owned span completion."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, AsyncIterator, Mapping

from ulid import ULID

from .domain_payloads import SpanCompleted, ToolError

if TYPE_CHECKING:
    from .backend import MessageBusBackend

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TraceContext:
    trace_id: str
    span_id: str
    parent_span_id: str | None


@dataclass(frozen=True, slots=True)
class _TraceScope:
    context: TraceContext
    turn_id: str | None


_scope: contextvars.ContextVar[_TraceScope | None] = contextvars.ContextVar("magi_trace", default=None)


def current_trace_context() -> TraceContext | None:
    scope = _scope.get()
    return scope.context if scope else None


class Span:
    """Mutable operation state local to the producer. Only identity flows to child tasks."""

    def __init__(
        self, *, node_type: str, name: str, context: TraceContext, started_at_ms: int, turn_id: str | None,
    ) -> None:
        self._context = context
        self._node_type = node_type
        self._name = name
        self._turn_id = turn_id
        self._started_at_ms = started_at_ms
        self._attributes: dict[str, Any] = {}
        self._status = "ok"
        self._error: ToolError | None = None
        self._result_preview: str | None = None

    @property
    def context(self) -> TraceContext:
        return self._context

    def set_attributes(self, attrs: Mapping[str, Any]) -> None:
        self._attributes.update(attrs)

    def record_error(self, kind: str, message: str) -> None:
        self._status = "error"
        self._error = ToolError(type=kind, message=message[:1000], truncated=len(message) > 1000)

    def set_result_preview(self, preview: str | None) -> None:
        self._result_preview = preview

    def complete(self, ended_at_ms: int, *, cancelled: bool = False) -> SpanCompleted:
        return SpanCompleted(
            span_id=self.context.span_id,
            trace_id=self.context.trace_id,
            parent_span_id=self.context.parent_span_id,
            node_type=self._node_type,
            name=self._name,
            status="cancelled" if cancelled else self._status,
            started_at_ms=self._started_at_ms,
            ended_at_ms=ended_at_ms,
            duration_ms=max(0, ended_at_ms - self._started_at_ms),
            error=self._error,
            result_preview=self._result_preview,
            turn_id=self._turn_id,
            attributes=dict(self._attributes),
        )


def resolve_event_bus() -> MessageBusBackend | None:
    from ..core.container import optional_binding

    bus: MessageBusBackend | None = optional_binding("message_bus")
    return bus


async def publish_completed_span(
    payload: SpanCompleted, *, source: str, event_bus: MessageBusBackend | None = None,
) -> None:
    """Await admission to the local bus, independent of subscriber completion."""
    from .events import Event, EventTypes

    try:
        bus = event_bus if event_bus is not None else resolve_event_bus()
        if bus is None:
            return
        accepted = await bus.publish(Event(
            type=EventTypes.SPAN_COMPLETED,
            data=payload,
            source=source,
            trace_context=TraceContext(payload.trace_id, payload.span_id, payload.parent_span_id),
        ))
        if accepted is False:
            logger.warning("Span publication rejected (span=%s)", payload.span_id)
    except Exception:
        logger.exception("Span publication failed (span=%s)", payload.span_id)


@asynccontextmanager
async def start_async_span(
    *,
    node_type: str = "span",
    name: str = "",
    trace_id: str | None = None,
    parent_span_id: str | None = None,
    turn_id: str | None = None,
) -> AsyncIterator[Span]:
    parent = _scope.get()
    if parent is not None and trace_id is not None and trace_id != parent.context.trace_id:
        parent = None
    context = TraceContext(
        trace_id=trace_id or (parent.context.trace_id if parent else str(ULID())),
        span_id=str(ULID()),
        parent_span_id=parent.context.span_id if parent else parent_span_id,
    )
    if turn_id is None and parent is not None:
        turn_id = parent.turn_id
    span = Span(
        node_type=node_type, name=name, context=context, turn_id=turn_id,
        started_at_ms=int(time.time() * 1000),
    )
    token = _scope.set(_TraceScope(context, turn_id))
    cancelled = False
    try:
        yield span
    except asyncio.CancelledError:
        cancelled = True
        raise
    except BaseException as exc:
        span.record_error(type(exc).__name__, str(exc))
        raise
    finally:
        _scope.reset(token)
        await publish_completed_span(span.complete(int(time.time() * 1000), cancelled=cancelled), source="tracing")
