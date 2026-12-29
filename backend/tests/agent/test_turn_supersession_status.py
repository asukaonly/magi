"""Tests for chat turn supersession status semantics."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from magi.chat import ChatTurnRecord
from magi.chat.task_agent.postprocess.turn_writes import ChatTurnStateWriter


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "expected"), [("message", "merged"), ("replace", "interrupted")]
)
async def test_supersession_writes_same_terminal_status_to_chat_and_trace(reason, expected) -> None:
    original = ChatTurnRecord(
        turn_id="turn-1",
        session_id="session-1",
        user_id="user-1",
        trace_id=None,
        status="running",
        response_mode="final_only",
        execution_mode=None,
        ux_plan_json="{}",
        created_at_ms=100,
        updated_at_ms=100,
        completed_at_ms=None,
        error_text=None,
    )

    class _Store:
        saved: ChatTurnRecord | None = None

        async def get_turn(self, turn_id: str) -> ChatTurnRecord | None:
            return original if turn_id == original.turn_id else None

        async def upsert_turn(self, turn: ChatTurnRecord) -> None:
            self.saved = turn

    store = _Store()
    writer = ChatTurnStateWriter(
        chat_store=store,  # type: ignore[arg-type]
    )
    await writer.persist_turn_supersession(
        turn_id="turn-1",
        anchor_turn_id="turn-2",
        reason=reason,
        updated_at_ms=200,
    )

    assert store.saved is not None
    assert store.saved.status == expected
    assert store.saved.supersession_reason == expected

    from magi.chat.task_agent.postprocess_service import ChatPostProcessService
    from unittest.mock import AsyncMock

    bus = SimpleNamespace(publish=AsyncMock())
    service = ChatPostProcessService(
        agent_id="chat:user-1", context_assembler=SimpleNamespace(tool_state_view=None),
        chat_store=store, runtime_trace_store=SimpleNamespace(), event_bus=bus, get_event_emitter=lambda: None,
    )
    await service._trace_closed_turn(store.saved)
    bus.publish.assert_awaited_once()
    span = bus.publish.await_args.args[0].data
    assert span.node_type == "turn"
    assert span.status == expected
    assert span.attributes["superseded_by_turn_id"] == "turn-2"
    assert span.attributes["supersession_reason"] == expected
