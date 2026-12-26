"""Stable turn identity at the inbound channel boundary."""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from magi_plugin_sdk.channels import ChannelSessionMapping

import pytest

from magi.channels.dispatcher import ChannelMessageDispatcher
from magi_plugin_sdk.channels import (
    ChannelInboundClearStrategy,
    ChannelInboundContext,
    ChannelProviderTimeEvidence,
)


class _AllowingBoundary:
    @asynccontextmanager
    async def operation(self, _context, **_kwargs):
        yield


_INBOUND_CONTEXT = ChannelInboundContext(
    channel_type="telegram",
    stream_id="account-1",
    admission_evidence=ChannelProviderTimeEvidence(provider_occurred_at_ms=1),
    clear_generation=0,
)


class _RecordingDispatch:
    def __init__(self) -> None:
        self.requests: list[dict[str, object]] = []

    async def __call__(self, **kwargs: object) -> SimpleNamespace:
        self.requests.append(dict(kwargs))
        return SimpleNamespace(
            success=True,
            user_id=kwargs["user_id"],
            session_id=kwargs["session_id"],
            turn_id=kwargs["client_turn_id"],
            message_id="message-1",
            error_code=None,
            error_message=None,
            queue_size=0,
        )


async def _forwarded_turn_id(
    recorder: _RecordingDispatch, approve_private_binding,
    *,
    source: str = "telegram",
    client_turn_id: str | None = None,
    metadata: dict[str, object] | None = None,
) -> object:
    metadata = {"external_chat_id": "owned-chat", **(metadata or {}), "external_user_id": "me"}
    mapping = ChannelSessionMapping(
        channel_type=source, external_chat_id=str(metadata["external_chat_id"]),
        magi_session_id="session-1", magi_user_id="local_user", metadata_json='{"external_user_id":"me"}',
        external_thread_id=metadata.get("external_thread_id"),
    )
    approve_private_binding(mapping)
    dispatcher = ChannelMessageDispatcher(
        channel_type=source,
        inbound_clear_strategy=ChannelInboundClearStrategy.PROVIDER_TIME,
        ingress_boundary=_AllowingBoundary(), message_dispatcher=recorder,
        session_mapper=SimpleNamespace(lookup_by_session=AsyncMock(return_value=mapping)),
    )
    await dispatcher.dispatch_user_message(
        inbound_context=_INBOUND_CONTEXT,
        source=source,
        user_id="local_user",
        message="hello",
        session_id="session-1",
        client_turn_id=client_turn_id,
        metadata=metadata,
    )
    return recorder.requests[-1]["client_turn_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "identity",
    [
        {
            "account_id": "bot-account-1",
            "external_chat_id": "chat/@with unsafe characters",
            "external_message_id": "message:42/7",
        },
        {"account_id": 7, "external_chat_id": -100123, "external_message_id": 42},
    ],
)
async def test_derives_stable_safe_turn_id_from_external_message_identity(identity, approve_private_binding) -> None:
    recorder = _RecordingDispatch()
    metadata = {**identity, "transport_timestamp": 12345}

    first = await _forwarded_turn_id(recorder, approve_private_binding, metadata=metadata)
    second = await _forwarded_turn_id(
        recorder, approve_private_binding,
        metadata={
            **{key: str(value) for key, value in identity.items()},
            "transport_timestamp": 99999,
        },
    )

    assert first == second
    assert isinstance(first, str)
    assert len(first) <= 128
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,128}", first)
    assert "chat" not in first
    assert "message" not in first


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changed_source", "changed_metadata"),
    [
        ("slack", {}),
        ("telegram", {"account_id": "bot-account-2"}),
        ("telegram", {"external_chat_id": "chat-2"}),
        ("telegram", {"external_thread_id": "topic-2"}),
        ("telegram", {"external_message_id": "message-2"}),
    ],
)
async def test_external_turn_id_is_scoped_to_channel_account_chat_thread_and_message(
    approve_private_binding, changed_source: str,
    changed_metadata: dict[str, object],
) -> None:
    recorder = _RecordingDispatch()
    base_metadata = {
        "account_id": "bot-account-1",
        "external_chat_id": "chat-1",
        "external_message_id": "message-1",
    }
    baseline = await _forwarded_turn_id(
        recorder, approve_private_binding,
        source="telegram",
        metadata=base_metadata,
    )
    changed = await _forwarded_turn_id(
        recorder, approve_private_binding,
        source=changed_source,
        metadata={**base_metadata, **changed_metadata},
    )

    assert changed != baseline


@pytest.mark.asyncio
async def test_explicit_client_turn_id_takes_priority(approve_private_binding) -> None:
    recorder = _RecordingDispatch()

    forwarded = await _forwarded_turn_id(
        recorder, approve_private_binding,
        client_turn_id="turn_plugin_supplied",
        metadata={
            "account_id": "bot-account-1",
            "external_chat_id": "chat-1",
            "external_message_id": "message-1",
        },
    )

    assert forwarded == "turn_plugin_supplied"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {"external_chat_id": "chat-1"},
        {"external_chat_id": "chat-1", "external_message_id": ""},
        {"external_chat_id": "chat-1", "external_message_id": True},
        {"external_chat_id": "chat-1", "external_message_id": {"id": "1"}},
    ],
)
async def test_does_not_invent_provider_identity_for_unidentified_messages(
    metadata: dict[str, object] | None, approve_private_binding,
) -> None:
    recorder = _RecordingDispatch()

    forwarded = await _forwarded_turn_id(recorder, approve_private_binding, metadata=metadata)

    assert forwarded is None


@pytest.mark.asyncio
@pytest.mark.parametrize("wrong_owner", ["connection", "user", "missing"])
async def test_dispatch_rejects_foreign_or_missing_session_origin(wrong_owner):
    from magi_plugin_sdk.channels import ChannelInboundRejectedError
    mapping = ChannelSessionMapping(
        channel_type="other:telegram" if wrong_owner == "connection" else "telegram",
        external_chat_id="chat", magi_session_id="session-1",
        magi_user_id="another-user" if wrong_owner == "user" else "local_user",
    )
    recorder = _RecordingDispatch()
    dispatcher = ChannelMessageDispatcher(
        channel_type="telegram", inbound_clear_strategy=ChannelInboundClearStrategy.PROVIDER_TIME,
        ingress_boundary=_AllowingBoundary(), message_dispatcher=recorder,
        session_mapper=SimpleNamespace(lookup_by_session=AsyncMock(
            return_value=None if wrong_owner == "missing" else mapping,
        )),
    )
    with pytest.raises(ChannelInboundRejectedError):
        await dispatcher.dispatch_user_message(
            inbound_context=_INBOUND_CONTEXT, source="telegram", user_id="local_user",
            message="hello", session_id="session-1",
        )
    assert recorder.requests == []
