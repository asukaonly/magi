"""Verified private bindings used by outreach tests."""

from magi_plugin_sdk.channels import ChannelSessionMapping
from magi.channels.private_access import owner_reference
from magi.config import get_config


def mapping(channel="telegram", chat="X1", *, sender="first"):
    return ChannelSessionMapping(
        channel, chat, "s1", "local_user", external_thread_id="thread",
        metadata_json='{"external_user_id":"' + sender + '"}',
    )


def approve(monkeypatch):
    config = get_config().model_copy(deep=True)
    config.agent.memory.owner_channel_refs = [
        owner_reference(mapping()), owner_reference(mapping(sender="second")), owner_reference(mapping("weixin")),
    ]
    monkeypatch.setattr("magi.channels.private_access.get_config", lambda: config)
    return config
