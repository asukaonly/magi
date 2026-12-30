from __future__ import annotations
import pytest
from magi.events.domain_payloads import TaskContext, UserMessageReceived
from magi.events.events import Event, EventTypes
from magi.events.tracing import TraceContext, start_async_span
from magi.memory.event_translation import translate


def _basic_event(**kw):
    return Event(
        type=EventTypes.USER_MESSAGE_RECEIVED,
        data=UserMessageReceived("message-1", "hi", TaskContext("s", "t", None, "u")),
        source="chat",
        **kw,
    )


def test_normalization_preserves_producer_identity_and_no_ambient_causation():
    event = _basic_event(event_id="producer")
    result = translate(event)
    assert result.event_id == event.event_id
    assert result.causation_id is None


@pytest.mark.parametrize("missing_id", [None, ""])
def test_missing_producer_identity_is_not_regenerated_during_replay(missing_id):
    event = _basic_event()
    event.event_id = missing_id
    with pytest.raises(ValueError, match="identity"):
        translate(event)


@pytest.mark.parametrize("has_trace", [False, True])
def test_normalized_envelope_preserves_causation_and_optional_trace(has_trace):
    trace = (
        TraceContext(trace_id="trace-x", span_id="span-y", parent_span_id="parent-z")
        if has_trace
        else None
    )
    event = _basic_event(causation_id="parent-event", trace_context=trace)
    result = translate(event)
    assert result.causation_id == "parent-event"
    assert (result.trace_id, result.span_id, result.parent_span_id) == (
        ("trace-x", "span-y", "parent-z") if has_trace else (None, None, None)
    )


@pytest.mark.asyncio
async def test_inside_span_event_normalize_picks_up_trace_columns():
    async with start_async_span() as span:
        ctx = span.context
        e = _basic_event()
    me = translate(e)
    assert me.trace_id == ctx.trace_id
    assert me.span_id == ctx.span_id
    assert me.parent_span_id == ctx.parent_span_id
