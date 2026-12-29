from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

@pytest.mark.parametrize(
    "snapshot,turn_id", [(None, None), ({"trace_id": "trace-canary"}, "turn-3")]
)
@pytest.mark.asyncio
async def test_trace_port_forwards_scope_and_preserves_missing_or_present_results(
    monkeypatch, snapshot, turn_id
):
    from magi.bootstrap.tool_capabilities import build_tool_capabilities, reset_tool_capabilities
    from magi.runtime_trace.chat_trace import read_service

    reader = SimpleNamespace(
        aget_execution_detail=AsyncMock(return_value=snapshot),
        latest_turn_id=AsyncMock(return_value=turn_id),
    )
    monkeypatch.setattr(read_service, "get_chat_trace_read_service", lambda: reader)
    reset_tool_capabilities()
    try:
        trace = build_tool_capabilities().trace
        assert (
            await trace.get_trace_snapshot(user_id="user-1", session_id="session-2", turn_id="turn-3")
            is snapshot
        )
        assert await trace.latest_turn_id(
            user_id="user-1", session_id="session-2", before_turn_id="current"
        ) == turn_id
        reader.aget_execution_detail.assert_awaited_once_with(
            user_id="user-1", session_id="session-2", turn_id="turn-3"
        )
        reader.latest_turn_id.assert_awaited_once_with(
            user_id="user-1", session_id="session-2", before_turn_id="current"
        )
    finally:
        reset_tool_capabilities()
