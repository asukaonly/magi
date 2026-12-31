"""Keep every active user constraint through tool rounds and model-context commits."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from _shared.run_inputs import scripted_control

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.task_budget import task_execution_budget_scope
from magi.agent.turn_input import UserTurnInput
from magi.chat.contracts import ChatSessionRecord
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.model_context_port import ChatModelContextPort
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import RunInputMessage
from magi.control.run_plan import apply_plan_mutation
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
    control, inputs = scripted_control()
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
            inputs.append(RunInputMessage(content=CORRECTION, metadata={"turn_id": "t2"}))
        if len(results) == rounds:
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
    # The second provider response predates the correction and must be discarded.
    assert seen == [(0, True, 0), (0, True, 1)] + [(1, True, i) for i in range(1, rounds + 1)]
    snapshot = await store.load_model_context(session_id="demo", run_id="run-1")
    assert str(snapshot.to_prompt_messages()).count(CORRECTION) == 1
    revisions = [e["payload"]["instruction_version"] for e in events if e["event_type"] == "model_attempt"]
    assert revisions == [0, 0] + [1] * rounds
    assert len([e for e in events if e["event_type"] == "control_received"]) == 1
    assert CORRECTION not in str(events)


@pytest.mark.asyncio
@pytest.mark.parametrize("at_approval", [False, True])
async def test_steer_cancels_undispatched_action_and_only_accepts_corrected_target(
    tmp_path, at_approval, runtime_paths_with_schema,
):
    from magi.agent.background import BackgroundTaskStore
    from magi.agent.execution.function_calling.types import ToolCall
    from magi.tools.builtin.file_write_tool import FileWriteTool

    control, inputs = scripted_control()
    correction = RunInputMessage(content="改成读取 B.txt。", metadata={"turn_id": "t2"})
    (tmp_path / "B.txt").write_text("b")

    class SteeringGateway(AllowAllPermissionGateway):
        async def gate(self, **kwargs):
            if at_approval and kwargs["tool_name"] == "file_write":
                inputs.append(correction)
            return await super().gate(**kwargs)

    registry = ToolRegistry()
    registry.register(FileReadTool)
    registry.register(FileWriteTool)
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    host = FunctionCallingOrchestrator(
        registry, llm_adapter=SimpleNamespace(model_name="test", provider_name="test"),
        permission_gateway=SteeringGateway(),
    )
    seen = []

    async def decide(**kwargs):
        seen.append(str(kwargs["messages"]))
        if len(seen) == 1:
            if not at_approval:
                inputs.append(correction)
            call = ToolCall("w", "file_write", {"path": "A.txt", "content": "stale"})
        elif len(seen) == 2:
            call = ToolCall("r", "file_read", {"path": "B.txt"})
        else:
            return {"content": "已读取 B.txt。", "assistant_message": {"role": "assistant", "content": "已读取 B.txt。"}}
        return {
            "assistant_message": {
                "role": "assistant", "content": "", "tool_calls": [
                    {"id": call.id, "type": "function", "function": {
                        "name": call.name, "arguments": json.dumps(call.arguments),
                    }},
                ],
            },
            "tool_calls": [call],
        }

    host._call_llm_with_tools = decide
    outcome = await host.run(AgentRunRequest(
        turn=UserTurnInput(text="读取 A.txt。"), selected_tools=["file_write", "file_read"], user_id="owner",
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT, session_id="s", turn_id="t1",
        control=control, execution_workspace=str(tmp_path),
    ))
    assert not (tmp_path / "A.txt").exists()
    assert outcome.status == "completed" and outcome.delivery_status == "completed"
    assert [text.count(correction.content) for text in seen] == [0, 1, 1]
    assert ("INSTRUCTION_CHANGED" in seen[1] or "new instructions" in seen[1]) == at_approval


@pytest.mark.asyncio
async def test_followup_during_final_resets_stream_without_guessing_the_new_intent():
    from magi.llm.streaming_events import get_stream_sink, stream_scope

    registry = ToolRegistry()
    registry.register(FileReadTool)
    control, inputs = scripted_control()
    host = FunctionCallingOrchestrator(
        registry, llm_adapter=SimpleNamespace(model_name="test", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    streamed = []
    sink = AsyncMock()

    async def decide(**kwargs):
        streamed.append(get_stream_sink() is not None)
        if len(streamed) == 1:
            inputs.append(RunInputMessage(content="请打开 notes.md 文件。"))
            text = "Earlier answer."
        else:
            assert "Earlier answer." not in str(kwargs["messages"])
            text = "请确认文件所在的目录。"
        return {"content": text, "assistant_message": {"role": "assistant", "content": text}}

    host._call_llm_with_tools = decide
    async with stream_scope(sink):
        outcome = await host.run(AgentRunRequest(
            turn=UserTurnInput(text="先等一下"), selected_tools=["file_read"], user_id="owner",
            session_id="s", turn_id="t1", control=control, system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        ))
    assert streamed == [True, True]
    assert any(call.args[0].kind == "text_reset" for call in sink.await_args_list)
    assert outcome.status == "completed" and outcome.content == "请确认文件所在的目录。"
    assert not outcome.streaming_held


@pytest.mark.asyncio
async def test_decline_and_steering_are_checkpointed_separately_from_repair_messages():
    from magi.agent.execution.checkpoint import AgentRunCheckpoint
    from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
    from magi.agent.execution.reasoning import ReasoningState

    host = FunctionCallingOrchestrator(
        ToolRegistry(), llm_adapter=SimpleNamespace(model_name="test", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(),
    )
    runner = FunctionCallingLoopRunner(host)
    request = AgentRunRequest(
        turn=UserTurnInput(text="读取 A.txt"), selected_tools=[], user_id="owner",
        session_id="s", turn_id="t1", system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
    )
    state = runner._build_initial_state(request)
    state.reasoning_state = ReasoningState.start(state.reasoning_policy)
    control, inputs = scripted_control()
    inputs.append(RunInputMessage(content="改为 B.txt。先别查我的记录。"))
    await runner._poll_control_boundary(state, control, request)
    from magi.utils.model_context_messages import ModelContextItemKind, build_runtime_message
    state.messages.append(build_runtime_message(ModelContextItemKind.RUNTIME_CONTROL, "Read C.txt."))
    snapshot = host._build_checkpoint(state, reason="suspend", note="")
    restored = AgentRunCheckpoint.from_dict(snapshot.to_dict())
    resumed = runner._build_initial_state(AgentRunRequest(
        turn=UserTurnInput(text="Continue"), selected_tools=[], user_id="owner",
        session_id="s", turn_id="t1", system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT, checkpoint=restored,
    ))
    assert not resumed.allow_memory_lookup and "memory_query" in resumed.suppressed_tool_names
    assert resumed.instructions.version == 1 and resumed.instructions.text == "读取 A.txt\n改为 B.txt。先别查我的记录。"


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("blocked_plan", [False, True])
async def test_answer_candidates_stay_out_of_working_history_and_progress(fallback, blocked_plan):
    draft = "I read notes.md, candidate-741."
    plan = apply_plan_mutation(
        None, session_id="s", run_id="t1", plan_id=None, expected_version=0, required=True, status=None,
        item_mutations=[{
            "content": "Read notes.md", "proof": "file_read", "target": "notes.md",
            "status": "blocked", "blocked_reason": "File unavailable",
        }],
    ) if blocked_plan else None
    events, commits = [], []
    registry = ToolRegistry()
    registry.register(FileReadTool)
    host = FunctionCallingOrchestrator(
        registry, llm_adapter=SimpleNamespace(model_name="test", provider_name="test"),
        permission_gateway=AllowAllPermissionGateway(), loop_event_callback=events.append,
    )

    async def commit(**kwargs):
        commits.append(str(kwargs["messages"]))

    async def propose(**kwargs):
        return {"content": draft, "assistant_message": {"role": "assistant", "content": draft}}

    host._call_llm_with_tools = propose
    host._call_llm_without_tools = propose
    async with task_execution_budget_scope(max_llm_calls=1 if fallback else 3):
        result = await host.run(AgentRunRequest(
            turn=UserTurnInput(text="Read notes.md"),
            run_plan_reader=SimpleNamespace(current=lambda: plan),
            selected_tools=["file_read"], user_id="owner", session_id="s", turn_id="t1",
            system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            model_context_port=SimpleNamespace(commit=commit),
        ))
    assert result.status == ("blocked" if blocked_plan else "completed")
    assert (draft in result.content) is not blocked_plan
    assert commits and "candidate-741" not in str(commits)
    assert "candidate-741" not in str(events)
