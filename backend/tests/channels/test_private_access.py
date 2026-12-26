"""An ingress mapping or a delivery destination alone never proves the owner's identity."""
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from magi_plugin_sdk.channels import (
    ChannelInboundClearStrategy,
    ChannelInboundContext,
    ChannelInboundRejectedError,
    ChannelProviderTimeEvidence,
    ChannelSessionMapping,
    ChannelTarget,
)
from magi_plugin_sdk.delivery import DeliveryContent

from magi.channels.control_commands import HostControlPort
from magi.channels.dispatcher import ChannelMessageDispatcher
from magi.channels.private_access import OwnerMessageSender, is_owner_binding, owner_reference
from magi.delivery.worker import DeliveryRejected

BINDING = ChannelSessionMapping("account:tg", "dm", "sid", "local_user", metadata_json='{"external_user_id":"me"}')
INBOUND = ChannelInboundContext("account:tg", "stream", ChannelProviderTimeEvidence(1), 0)


@asynccontextmanager
async def _operation(*args, **kwargs):
    yield


def test_identity_proof_is_narrow_and_reset_does_not_change_recipient(approve_private_binding):
    assert not is_owner_binding(BINDING)
    approve_private_binding(BINDING)
    assert is_owner_binding(replace(BINDING, magi_session_id="new"))
    for changed in [
        dict(is_group=True), dict(magi_user_id="other"), dict(metadata_json='{"external_user_id":"else"}'),
        dict(external_chat_id="other"), dict(channel_type="another:tg"), dict(external_thread_id="other"),
        dict(metadata_json='["me"]'), dict(metadata_json="{"), dict(metadata_json='{"external_user_id":" "}'),
    ]:
        assert not is_owner_binding(replace(BINDING, **changed))
    assert owner_reference(replace(BINDING, is_group=True)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["/reset", "/approve", "my private notes"])
@pytest.mark.parametrize("case", ["unconfirmed", "other-sender", "other-chat", "other-session", "group", "stale"])
async def test_admission_precedes_every_command_and_message(approve_private_binding, message, case):
    if case != "unconfirmed":
        approve_private_binding(BINDING)
    mapping = replace(BINDING, is_group=case == "group")
    mapper = SimpleNamespace(lookup_by_session=AsyncMock(return_value=None if case == "stale" else mapping),
                             delete_mapping=AsyncMock())
    broker, registry, submit = Mock(), Mock(), AsyncMock()
    args = dict(ingress_boundary=SimpleNamespace(operation=_operation), session_mapper=mapper,
                permission_registry=registry, interaction_broker=broker)
    control = HostControlPort(**args)
    dispatcher = ChannelMessageDispatcher(
        **args, channel_type="account:tg", inbound_clear_strategy=ChannelInboundClearStrategy.PROVIDER_TIME,
        message_dispatcher=submit,
    )
    sender = dict(external_chat_id="other" if case == "other-chat" else "dm",
                  external_user_id="other" if case == "other-sender" else "me")
    turn = dict(inbound_context=INBOUND, message=message, session_id="other" if case == "other-session" else "sid")
    with pytest.raises(ChannelInboundRejectedError):
        await control.handle_command(**turn, channel_type="account:tg", **sender)
    with pytest.raises(ChannelInboundRejectedError):
        await dispatcher.dispatch_user_message(
            **turn, source="account:tg", user_id="local_user",
            metadata={**sender, "sender_ref": "local_user", "owner_id": "local_user",
                      "use_context": {"verified": True}, "visibility_scope": "owner_private"},
        )
    assert not broker.mock_calls and not registry.mock_calls
    mapper.delete_mapping.assert_not_called()
    submit.assert_not_called()


@pytest.mark.asyncio
async def test_owner_binding_cannot_be_reused_by_a_thread_or_group(approve_private_binding):
    approve_private_binding(BINDING)
    mapper = SimpleNamespace(lookup_by_session=AsyncMock(return_value=BINDING), delete_mapping=AsyncMock())
    dispatcher = ChannelMessageDispatcher(
        ingress_boundary=SimpleNamespace(operation=_operation), session_mapper=mapper,
        channel_type="account:tg", inbound_clear_strategy=ChannelInboundClearStrategy.PROVIDER_TIME,
    )
    for identity in [{"external_thread_id": "new"}, {"is_group": True}]:
        with pytest.raises(ChannelInboundRejectedError):
            await dispatcher.dispatch_user_message(
                inbound_context=INBOUND, source="account:tg", user_id="local_user", message="/reset", session_id="sid",
                metadata={"external_chat_id": "dm", "external_user_id": "me", **identity},
            )
    mapper.delete_mapping.assert_not_called()


@pytest.mark.asyncio
async def test_revocation_and_recipient_replacement_stop_prepared_delivery(approve_private_binding):
    refs = approve_private_binding(BINDING)
    mapper = SimpleNamespace(lookup=AsyncMock(return_value=BINDING))
    channel = SimpleNamespace(deliver=AsyncMock(), supports_idempotent_delivery=True)
    sender = OwnerMessageSender(channel, mapper)
    target = ChannelTarget("account:tg", "dm", magi_user_id="local_user")
    content = DeliveryContent("private")
    delivery = await sender.prepare(target, content)
    mapper.lookup.return_value = replace(BINDING, metadata_json='{"external_user_id":"else"}')
    with pytest.raises(DeliveryRejected):
        await delivery.send()
    mapper.lookup.return_value = BINDING
    refs.clear()
    with pytest.raises(DeliveryRejected):
        await delivery.send()
    with pytest.raises(DeliveryRejected):
        await sender.prepare(target, content)
    channel.deliver.assert_not_called()
