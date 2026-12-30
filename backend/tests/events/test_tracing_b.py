from __future__ import annotations
import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from magi.events.events import EventTypes
from magi.events.domain_payloads import SpanCompleted
from magi.events.tracing import (
    Span,
    TraceContext,
    current_trace_context,
    start_async_span,
)


@pytest.mark.parametrize("length", [4, 1000, 1001])
def test_span_exception_payload_preserves_error_and_reports_truncation(length):
    ctx = TraceContext(trace_id="t", span_id="s", parent_span_id=None)
    span = Span(node_type="span", name="x", context=ctx, started_at_ms=0, turn_id=None)
    message = "x" * length
    span.record_error("ValueError", message)
    payload = span.complete(ended_at_ms=5)
    assert payload.status == "error"
    assert payload.error is not None
    assert payload.error.type == "ValueError"
    assert payload.error.message == message[:1000]
    assert payload.error.truncated is (length > 1000)


def test_span_to_completed_payload_fields():
    ctx = TraceContext(trace_id="trace-1", span_id="span-1", parent_span_id="parent-1")
    span = Span(node_type="tool_invocation", name="shell", context=ctx, started_at_ms=100, turn_id="turn-1")
    span.set_attributes({"tool_name": "shell", "a": 1, "b": "two"})
    span.set_attributes({"a": 2, "c": 3.0, "d": True})
    span.record_error("OperationFailure", "failed")
    payload = span.complete(ended_at_ms=250)
    assert payload.span_id == "span-1"
    assert payload.trace_id == "trace-1"
    assert payload.parent_span_id == "parent-1"
    assert payload.node_type == "tool_invocation"
    assert payload.name == "shell"
    assert payload.started_at_ms == 100
    assert payload.ended_at_ms == 250
    assert payload.duration_ms == 150
    assert payload.attributes == {"tool_name": "shell", "a": 2, "b": "two", "c": 3.0, "d": True}
    assert payload.status == "error"
    assert payload.turn_id == "turn-1"


@pytest.mark.asyncio
@pytest.mark.parametrize("publisher", ["working", "missing", "failing"])
async def test_span_publication_observes_business_completion_and_restores_context(
    monkeypatch, publisher,
):
    from types import SimpleNamespace

    bus = SimpleNamespace(
        publish=AsyncMock(
            side_effect=RuntimeError("Bus unavailable") if publisher == "failing" else None,
            return_value=True,
        )
    )
    monkeypatch.setattr(
        "magi.events.tracing.resolve_event_bus", lambda: None if publisher == "missing" else bus
    )
    original_context = current_trace_context()
    async with start_async_span(node_type="tool_invocation", name="shell") as span:
        assert current_trace_context() is span.context
        span.set_attributes({"k": "v"})
    assert current_trace_context() is original_context
    if publisher == "missing":
        bus.publish.assert_not_awaited()
    else:
        bus.publish.assert_awaited_once()
        event = bus.publish.await_args.args[0]
        assert event.type == EventTypes.SPAN_COMPLETED
        assert event.source == "tracing"
        assert event.data.span_id == span.context.span_id
        assert event.data.trace_id == span.context.trace_id
        assert event.data.node_type == "tool_invocation"
        assert event.data.name == "shell"
        assert event.data.attributes == {"k": "v"}


@pytest.mark.asyncio
async def test_producer_waits_for_bus_admission():
    fake_bus = MagicMock()
    publish_completed = asyncio.Event()

    async def slow_publish(_event):
        await asyncio.sleep(0.05)
        publish_completed.set()
        return True

    fake_bus.publish = slow_publish
    with patch("magi.events.tracing.resolve_event_bus", return_value=fake_bus):
        async with start_async_span(node_type="span"):
            pass
        assert publish_completed.is_set()


@pytest.mark.asyncio
async def test_cancellation_sets_status_cancelled():
    captured: list[SpanCompleted] = []
    fake_bus = MagicMock()

    async def capture(event):
        captured.append(event.data)
        return True

    fake_bus.publish = capture

    async def cancellable():
        with patch("magi.events.tracing.resolve_event_bus", return_value=fake_bus):
            async with start_async_span(node_type="span"):
                await asyncio.sleep(10)

    task = asyncio.create_task(cancellable())
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(captured) == 1
    assert captured[0].status == "cancelled"


@pytest.mark.asyncio
async def test_exception_other_than_cancelled_records_exception():
    captured: list[SpanCompleted] = []
    fake_bus = MagicMock()

    async def capture(event):
        captured.append(event.data)
        return True

    fake_bus.publish = capture

    with patch("magi.events.tracing.resolve_event_bus", return_value=fake_bus):
        with pytest.raises(ValueError):
            async with start_async_span(node_type="span"):
                raise ValueError("kaboom")

    assert len(captured) == 1
    assert captured[0].status == "error"
    assert captured[0].error is not None
    assert captured[0].error.type == "ValueError"


@pytest.mark.asyncio
@pytest.mark.parametrize("turn_id", [None, "turn-99"])
async def test_published_child_inherits_parent_turn_and_restores_parent_context(
    monkeypatch, turn_id
):
    bus = MagicMock(publish=AsyncMock(return_value=True))
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    async with start_async_span(name="parent", turn_id=turn_id) as parent:
        async with start_async_span(name="child") as child:
            assert current_trace_context() is child.context
        assert current_trace_context() is parent.context
    assert bus.publish.await_count == 2
    events = {call.args[0].data.name: call.args[0].data for call in bus.publish.await_args_list}
    assert set(events) == {"parent", "child"}
    assert events["child"].turn_id == turn_id
    assert events["child"].parent_span_id == events["parent"].span_id
    assert events["child"].trace_id == events["parent"].trace_id
    assert events["child"].span_id != events["parent"].span_id


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["operation", "timestamped"])
async def test_completed_envelope_identifies_the_finished_span(monkeypatch, origin):
    from magi.runtime_trace.span_publisher import publish_trace_span

    bus = MagicMock(publish=AsyncMock(return_value=True))
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    async with start_async_span(name="parent"):
        if origin == "operation":
            async with start_async_span(name="child"):
                pass
        else:
            await publish_trace_span(
                event_bus=bus, node_type="span", name="child", trace_id="external",
                span_id="supplied", parent_span_id="other", started_at_ms=1, ended_at_ms=2,
            )
        event = bus.publish.await_args.args[0]
        assert event.data.name == "child"
        assert event.trace_context == TraceContext(
            event.data.trace_id, event.data.span_id, event.data.parent_span_id,
        )


@pytest.mark.asyncio
async def test_different_explicit_trace_cannot_borrow_parent_turn(monkeypatch):
    bus = MagicMock(publish=AsyncMock(return_value=True))
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: bus)
    async with start_async_span(trace_id="ambient", turn_id="outer"):
        async with start_async_span(trace_id="separate", parent_span_id="intended"):
            pass
        event = bus.publish.await_args.args[0]
        assert event.data.turn_id is None
        assert event.trace_context.parent_span_id == "intended"
        assert event.trace_context.trace_id == "separate"
