"""A worker must identify the message whose visible content it changed."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.channels import OutboundContent
from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt

from magi.plugins.process_proxies import ChannelProxy


@pytest.mark.parametrize("change", [
    {}, {"channel_id": "other"}, {"external_message_id": "other"}, {"delivery_id": "other"},
    {"magi_session_id": "other"}, {"delivered_at_ms": 0},
])
async def test_revision_requires_the_native_receipt_and_excludes_host_context(change):
    previous = DeliveryReceipt("work:mail", "native", 1, "session", "original")
    answer = DeliveryReceipt("mail", "native", 2, "session", "revision")
    owner = SimpleNamespace(
        connection=SimpleNamespace(connection_id="work"), invoke=AsyncMock(return_value=replace(answer, **change)),
    )
    channel = ChannelProxy(owner, {"channel_type": "mail", "supports_revision": True})
    update = DeliveryContent(text="edit", delivery_id="revision", message_payload={"secret": 42})
    if change:
        with pytest.raises(ValueError, match="revision"):
            await channel.revise(previous, update)
    else:
        assert await channel.revise(previous, update) == replace(answer, channel_id="work:mail")
    owner.invoke.assert_awaited_once_with(
        "channel", "revise", replace(previous, channel_id="mail"), OutboundContent(text="edit", delivery_id="revision"),
    )


async def test_revision_rejects_unaddressable_targets_before_worker_dispatch():
    owner = SimpleNamespace(connection=SimpleNamespace(connection_id="work"), invoke=AsyncMock())
    channel = ChannelProxy(owner, {"channel_type": "mail", "supports_revision": True})
    receipt = DeliveryReceipt("work:mail", None, 1, "session", "original")
    with pytest.raises(ValueError, match="identity"):
        await channel.revise(receipt, DeliveryContent("edit"))
    with pytest.raises(PermissionError):
        await channel.revise(replace(receipt, channel_id="other:mail", external_message_id="123"), DeliveryContent("edit"))
    owner.invoke.assert_not_awaited()
