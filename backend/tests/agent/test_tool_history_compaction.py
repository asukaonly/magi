"""Keep every active user constraint through tool rounds and model-context commits."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.turn_input import UserTurnInput
from magi.chat.contracts import ChatSessionRecord
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.model_context_port import ChatModelContextPort
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import RunInputMessage, null_run_control
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderToolCall
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.registry import ToolRegistry

CORRECTION = "只分析十一月的记录"


@pytest.mark.asyncio
@pytest.mark.parametrize("rounds", [11, 12, 13, 24])
async def test_interleaved_steering_survives_tool_rounds(tmp_path, rounds):
    from _shared.db_schema import apply_chain_schema

    apply_chain_schema("chat", tmp_path / "test.db")
    store = SqliteChatRepository(db_path=str(tmp_path / "test.db"))
    await store.upsert_session(
        ChatSessionRecord(
            session_id="demo",
            user_id="test",
            title="Demo",
            title_overridden=False,
            summary="",
            created_at_ms=1,
            updated_at_ms=1,
            last_message_at_ms=None,
            last_user_message_at_ms=None,
            last_message_preview="",
            last_user_message_preview="",
            message_count=0,
            archived_at_ms=None,
            deleted_at_ms=None,
        )
    )
    port = ChatModelContextPort(store=store, session_id="demo", revision=0)
    control = null_run_control()
    registry = ToolRegistry()
    registry.register(FileReadTool)
    resolved = ResolvedModel(
        SimpleNamespace(model_name="stub", provider_name="test"),
        ModelContextProfile("test", "stub", 128_000, 1024),
    )
    events = []
    host = FunctionCallingOrchestrator(
        registry, active_model_provider=lambda: resolved, permission_gateway=AllowAllPermissionGateway(),
        runtime_trace_store=AsyncMock(append_run_event=AsyncMock(side_effect=events.append)),
    )
    seen = []

    async def fake_provider(bridge, **kwargs):
        n = len(seen) + 1
        messages = kwargs["messages"]
        calls = [call["id"] for message in messages for call in message.get("tool_calls", [])]
        results = [message["tool_call_id"] for message in messages if message["role"] == "tool"]
        seen.append((str(messages).count(CORRECTION), calls == results, len(results)))
        if n == 2:
            await control.input_queue.push(RunInputMessage(content=CORRECTION, metadata={"turn_id": "t2"}))
        if n > rounds:
            return ProviderResponse(content="Done.")
        path = tmp_path / f"demo-{n}.txt"
        path.write_text("done")
        args = {"path": str(path)}
        tool_call = {
            "id": f"call{n}",
            "type": "function",
            "function": {"name": "file_read", "arguments": json.dumps(args)},
        }
        return ProviderResponse(
            tool_calls=[ProviderToolCall(tool_call["id"], "file_read", args)],
            assistant_message={
                "role": "assistant",
                "content": "",
                "tool_calls": [tool_call],
            },
        )

    with patch.object(LLMProviderBridge, "chat_with_tools", fake_provider):
        outcome = await host.run(
            AgentRunRequest(
                turn=UserTurnInput(text="分析这批报告"),
                system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
                selected_tools=["file_read"],
                user_id="test",
                control=control,
                session_id="demo",
                execution_workspace=str(tmp_path),
                run_id="run-1",
                turn_id="t1",
                model_context_port=port,
                working_context="Check each file.",
                runtime_world_state="Test environment",
            )
        )
    assert outcome.status == "completed"
    assert seen == [(int(i >= 2), True, i) for i in range(rounds + 1)]
    snapshot = await store.load_model_context(session_id="demo", run_id="run-1")
    assert str(snapshot.to_prompt_messages()).count(CORRECTION) == 1
    revisions = [e["payload"]["instruction_version"] for e in events if e["event_type"] == "model_attempt"]
    assert revisions == [0, 0] + [1] * (rounds - 1)
    assert len([e for e in events if e["event_type"] == "control_received"]) == 1
    assert CORRECTION not in str(events)
