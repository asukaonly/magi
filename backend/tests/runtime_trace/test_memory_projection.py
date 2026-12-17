"""Chat memory projection hints use the existing runtime notification feed."""

import json
from unittest.mock import AsyncMock, patch

import pytest

from magi.runtime_trace.memory_projection import notify_chat_memory_projected


@pytest.mark.asyncio
async def test_hint_is_scoped_and_contains_only_chat_identifiers() -> None:
    source = {"user_id": "u", "session_id": "s", "message_id": "m"}
    with patch("magi.runtime_trace.memory_projection.resolve_runtime_trace_store") as resolve:
        append = resolve.return_value.append_notification = AsyncMock()
        for key in source:
            await notify_chat_memory_projected(**{**source, key: " "})
        append.assert_not_awaited()
        await notify_chat_memory_projected(**source)
        append.assert_awaited_once()
        record = append.await_args.args[0]
        assert (record.channel, record.user_id, record.session_id) == ("chat_memory_projected", "u", "s")
        assert json.loads(record.payload_json) == source


@pytest.mark.asyncio
async def test_hint_delivery_is_best_effort() -> None:
    with patch("magi.runtime_trace.memory_projection.resolve_runtime_trace_store") as resolve:
        append = resolve.return_value.append_notification = AsyncMock(side_effect=RuntimeError("Unavailable"))
        await notify_chat_memory_projected(user_id="u", session_id="s", message_id="m")
        append.assert_awaited_once()
