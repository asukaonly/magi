"""Prompt cache boundaries are session-local and independent of trace storage."""

import pytest

from magi.agent.execution.function_calling.types import ToolObservation
from magi.chat.task_agent.tool_state_view import ChatToolStateView


def test_tool_state_view_keeps_recent_bounded_records_and_normalizes_handles():
    view = ChatToolStateView()
    for index in range(105):
        view.record(ToolObservation(
            "user", "session", str(index), "photo_resolver", True, 42,
            data={"summary": "Resolved one photo", "asset_ref_id": "asset-1"},
        ))
    state = view.recent_state(("user", "session"), limit=200)
    assert len(state) == 100
    assert [row["turn_id"] for row in state] == [str(index) for index in range(104, 4, -1)]
    assert state[0] == {
        "tool_name": "photo_resolver", "status": "success", "turn_id": "104",
        "execution_time_ms": 42, "outcome": "Resolved one photo", "handles": ["asset_ref_id:asset-1"],
    }
    assert view.recent_state(("other", "session")) == []
    assert ChatToolStateView().recent_state(("user", "session")) == []


def test_error_cache_eviction_do_not_cross_sessions():
    view = ChatToolStateView()
    for session in ("phone", "desktop"):
        view.record(ToolObservation(
            "user", session, "turn", "light", False, 12,
            error_code="OFFLINE", error="Device is unavailable", data={"next_action": "Check connection"},
        ))
    assert view.recent_errors(("user", "phone"))[0]["next_action"] == "Check connection"
    view.evict(("user", "phone"))
    assert view.recent_errors(("user", "phone")) == []
    assert len(view.recent_errors(("user", "desktop"))) == 1
    view.evict(("user", "desktop"))
    assert view.recent_state(("user", "desktop")) == []


def test_private_tool_cache_retains_status_without_arguments_handles_or_echoed_errors():
    from unittest.mock import Mock

    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    view = ChatToolStateView()
    use = UseContext.capture(
        owner_id="user-1", sender_ref="user-1", persona_id=None, purpose="chat", visibility_scope=OWNER_PRIVATE,
    )
    with bind_use(use):
        use.evidence.include(Mock(), Mock(), [], {}, derived=True)
        view.record(ToolObservation(
            "user", "session", "1", "preview", False, 17,
            error_code="hidden-code", error="hidden-error",
            data={"summary": "hidden-summary", "asset_ref_id": "hidden-asset", "next_action": "hidden-action"},
        ))
    state = view.recent_state(("user", "session"))
    assert state[0]["tool_name"] == "preview" and state[0]["status"] == "error"
    assert "hidden" not in str(state) + str(view.recent_errors(("user", "session")))


@pytest.mark.asyncio
async def test_history_and_recent_tools_distinguish_user_and_session_components():
    from magi.chat.task_agent.context_assembler import ChatContextAssembler

    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from magi_plugin_sdk.storage_models.chat_reads import ChatAttachmentPage

    reads = SimpleNamespace(aget_session_attachment_page=AsyncMock(return_value=ChatAttachmentPage([], None)))
    sessions = ChatContextAssembler(chat_read_service_factory=lambda: reads, history_cache_max_sessions=2)
    history = await sessions.get_or_load_history_context("a::b", "c")
    alternate = await sessions.get_or_load_history_context("a", "b::c")
    assert history is not alternate
    first = sessions.history_key("a::b", "c")
    other = sessions.history_key("a", "b::c")
    sessions.tool_state_view.record(ToolObservation(*first, "t", "private", True, 0))
    assert sessions.tool_state_view.recent_state(other) == []
    assert history is await sessions.get_or_load_history_context("a::b", "c")
    sessions.tool_state_view.record(ToolObservation(*other, "t", "other", True, 0))
    await sessions.get_or_load_history_context("third", "session")
    assert sessions.tool_state_view.recent_state(other) == []
    assert sessions.tool_state_view.recent_state(first)[0]["tool_name"] == "private"


@pytest.fixture
async def observation_stores(runtime_paths_with_schema, tmp_path):
    from magi.memory.l0.working_memory import L0WorkingMemoryStore
    from magi.runtime_trace import RuntimeTraceStore

    memory = L0WorkingMemoryStore(checkpoint_db_path=str(tmp_path / "l0.db"), restore_on_restart=False)
    trace = RuntimeTraceStore(db_path=str(runtime_paths_with_schema.runtime_trace_db_path))
    await memory.initialize()
    await trace.initialize()
    try:
        yield memory, trace
    finally:
        await trace.shutdown()
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["cache", "duration", "bus", "evidence"])
async def test_chat_observation_keeps_only_prompt_fields(boundary, observation_stores):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from magi.agent.execution.function_calling.step_models import FunctionCallingStepState, StepExecutionContext
    from magi.agent.execution.function_calling.tool_batch_journal import FunctionCallingToolBatchJournal, ToolExecutionRecord
    from magi.agent.execution.function_calling.types import ToolCall, ToolCallResult
    from magi.agent.execution.instructions import RunInstructions
    from magi.chat.task_agent.chat_task_agent import ChatTaskAgent

    from magi.runtime_trace.ids import tool_span_id

    memory, trace = observation_stores
    agent = ChatTaskAgent(
        agent_id="u", llm_adapter=SimpleNamespace(), chat_read_service_factory=SimpleNamespace,
        unified_memory=SimpleNamespace(l0=memory), runtime_trace_store=trace,
    )
    agent._event_emitter = AsyncMock()
    host = agent.function_calling_orchestrator
    instructions = RunInstructions("A private instruction")
    state = FunctionCallingStepState(
        instructions=instructions, run_id="r", messages=[], effective_system_prompt="", tools=[],
    )
    ctx = StepExecutionContext(
        instructions=instructions, run_id="r", run_revision=0, user_id="u", session_id="s", turn_id="t",
        execution_preset="chat", execution_agent_id="chat:u", execution_workspace=None,
    )
    result = ToolCallResult(
        "call", "resolver", success=True, execution_time=0.25,
        data={"recall": {"summary": "One photo", "asset_ref_id": "asset"}, "bytes": "private body"},
    )
    await FunctionCallingToolBatchJournal(host).record_execution(
        state=state, ctx=ctx, iteration=1,
        record=ToolExecutionRecord(ToolCall("call", "resolver", {"path": "private path"}), result, "request"),
    )
    view = agent._context_assembler.tool_state_view
    recent, = view.recent_state(("u", "s"))
    assert recent["turn_id"] == "t"
    assert recent["outcome"] == "One photo"
    assert recent["handles"] == ["asset_ref_id:asset"]
    if boundary == "cache":
        assert "private" not in str(view._records)
        result.data["recall"]["asset_ref_id"] = "wrong"
        assert recent == view.recent_state(("u", "s"))[0]
    elif boundary == "duration":
        assert recent["execution_time_ms"] == 250
    elif boundary == "bus":
        assert agent._event_emitter.mock_calls == []
        assert (await memory.get_workbench("s"))["attention_items"] == []
    else:
        saved = await trace.get_tool_call(tool_span_id("r", 1, "call"))
        assert saved is not None and saved.turn_id == "t" and saved.tool_call_id == "call"
        assert saved.execution_time_ms == recent["execution_time_ms"]
        assert "private path" in saved.arguments_json and "private body" in saved.result_json


def test_tool_prompt_limits_fields_and_never_rewrites_oversized_handles():
    view = ChatToolStateView()
    view.record(ToolObservation(
        "u", "s", "t", "reader", False, 20, error="e" * 1000, error_code="failed",
        data={
            "message_id": ["private"], "task_id": "X" * 161, "worker_id": 42, "entity_id": True,
            "config_path": {"private": True}, "next_action": "a" * 1000, "summary": "S" * 1000,
        },
    ))
    item, = view.recent_state(("u", "s"))
    error, = view.recent_errors(("u", "s"))
    assert item["handles"] == ["worker_id:42"]
    assert item["outcome"] == "S" * 160
    assert error["config_path"] is None
    assert error["error_message"] == "e" * 160 and error["next_action"] == "a" * 160
    assert "private" not in str(view._records)
