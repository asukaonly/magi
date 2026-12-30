from __future__ import annotations
import pytest
from magi.events.events import Event, EventTypes
from magi.events.domain_payloads import UserMessageReceived, TaskContext
from magi.events.payload_helpers import expect_payload, PayloadTypeError


def _sample_event() -> Event:
    return Event(
        type=EventTypes.USER_MESSAGE_RECEIVED,
        data=UserMessageReceived(message_id="m", content="ok", context=TaskContext("s", "t", None, "u")),
    )


@pytest.mark.parametrize("kind", ["typed", "mapping", "none"])
def test_payload_guard_preserves_typed_identity_and_rejects_untyped_values(kind):
    event = _sample_event()
    if kind == "typed":
        assert expect_payload(event, UserMessageReceived) is event.data
    else:
        event.data = {"not": "a dataclass"} if kind == "mapping" else None
        with pytest.raises(PayloadTypeError):
            expect_payload(event, UserMessageReceived)
