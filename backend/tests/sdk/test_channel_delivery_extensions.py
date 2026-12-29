"""SDK Channel deliver/revise/retract extension tests."""
from __future__ import annotations

import pytest

from magi_plugin_sdk.delivery import DeliveryReceipt, DeliveryContent


def test_delivery_content_round_trips_through_to_dict() -> None:
    content = DeliveryContent(
        text="x", attachments=({"kind": "image", "uri": "a.png"},), formatting="markdown",
    )
    payload = content.to_dict()
    restored = DeliveryContent.from_dict(payload)
    assert restored == content


@pytest.mark.parametrize("delivery_id", [None, "delivery-1"])
@pytest.mark.parametrize("external_id", [None, "native-message-1"])
@pytest.mark.parametrize("session_id", ["", "session-1"])
def test_delivery_receipt_wire_identity_keeps_session_scope_and_is_immutable(
    external_id, session_id, delivery_id
):
    from dataclasses import FrozenInstanceError

    values = {"channel_id": "channel-1", "external_message_id": external_id, "delivered_at_ms": 100}
    if session_id:
        values["magi_session_id"] = session_id
    values["delivery_id"] = delivery_id
    receipt = DeliveryReceipt(**values)
    expected = {
        "channel_id": "channel-1",
        "external_message_id": external_id,
        "delivered_at_ms": 100,
        "magi_session_id": session_id,
        "delivery_id": delivery_id,
    }
    assert receipt.to_dict() == expected
    assert DeliveryReceipt.from_dict(values) == receipt
    assert DeliveryReceipt.from_dict(expected) == receipt
    with pytest.raises(FrozenInstanceError):
        receipt.channel_id = "other"


@pytest.fixture
def channel():
    from magi_plugin_sdk.channels import Channel

    class RecordingChannel(Channel):
        @property
        def channel_type(self):
            return "recording"

        async def start(self):
            pass

        async def stop(self):
            pass

        async def deliver(self, target, content):
            raise AssertionError("A revision must not send a new message")

        async def send_typing_indicator(self, target):
            pass

    return RecordingChannel()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["revise", "retract"])
async def test_base_revision_operations_reject_without_advertising_support(channel, operation):
    assert (
        channel.supports_streaming,
        channel.supports_revision,
        channel.supports_attachments,
    ) == (False, False, True)
    receipt = DeliveryReceipt(
        channel_id="recording",
        external_message_id="native-1",
        delivered_at_ms=1,
        magi_session_id="session-1",
    )
    arguments = (receipt, DeliveryContent(text="updated")) if operation == "revise" else (receipt,)
    with pytest.raises(NotImplementedError, match=operation):
        await getattr(channel, operation)(*arguments)


def test_only_full_delivery_is_a_channel_contract() -> None:
    from magi_plugin_sdk.channels import Channel
    from magi_plugin_sdk.worker_catalog import CHANNEL_METHODS

    assert "deliver" in Channel.__abstractmethods__
    assert "send_message" not in vars(Channel)
    assert "send_message" not in CHANNEL_METHODS


def test_worker_payload_is_limited_to_intended_output() -> None:
    from dataclasses import asdict
    from magi_plugin_sdk.channels import OutboundContent
    from magi_plugin_sdk.transport import ProtocolError, decode, encode

    content = DeliveryContent(
        "approved", attachments=({"id": "file"},), formatting="plaintext", delivery_id="stable",
        message_id="message", message_payload={"private": "note"}, turn_id="turn",
        persona_id="persona", trace_summary={"internal": True}, ux_plan={"private": "plan"},
    )
    outbound = decode(encode(content.outbound()))
    assert type(outbound) is OutboundContent
    assert asdict(outbound) == {
        "text": "approved", "attachments": ({"id": "file"},), "formatting": "plaintext", "delivery_id": "stable",
    }
    with pytest.raises(ProtocolError):
        encode(content)
