"""Helpers to publish SpanCompleted events without using the with-context machinery.

Callers such as the provider bridge and worker lifecycle already own their
start and end times. They publish one terminal span for each operation.
"""
from __future__ import annotations
import uuid
from typing import Any, Mapping, Optional

from magi.events.backend import MessageBusBackend
from magi.events.domain_payloads import SpanCompleted, ToolError
from magi.events.tracing import publish_completed_span


async def publish_trace_span(
    *,
    event_bus: MessageBusBackend | None = None,
    node_type: str,
    name: str,
    span_id: Optional[str] = None,
    trace_id: str,
    parent_span_id: Optional[str] = None,
    status: str = "ok",
    started_at_ms: int,
    ended_at_ms: int,
    error: Optional[ToolError] = None,
    result_preview: Optional[str] = None,
    turn_id: Optional[str] = None,
    attributes: Optional[Mapping[str, Any]] = None,
) -> None:
    """Complete an operation whose caller already owns its start and end times."""
    payload = SpanCompleted(
        span_id=span_id or str(uuid.uuid4()),
        trace_id=trace_id,
        parent_span_id=parent_span_id,
        node_type=node_type,
        name=name,
        status=status,
        started_at_ms=started_at_ms,
        ended_at_ms=ended_at_ms,
        duration_ms=max(0, ended_at_ms - started_at_ms),
        error=error,
        result_preview=result_preview,
        turn_id=turn_id,
        attributes=dict(attributes or {}),
    )
    await publish_completed_span(payload, source="trace_publisher", event_bus=event_bus)
