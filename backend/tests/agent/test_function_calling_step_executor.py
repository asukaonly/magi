from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from agent.agent_run_helpers import StubToolNames, run_agent
from agent.permission_helpers import AllowAllPermissionGateway

from magi.agent.execution.checkpoint import AgentRunCheckpoint
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall, ToolCallResult
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.agent.turn_input import UserTurnInput
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.utils.model_context_messages import (
    build_launch_context_message,
    build_runtime_world_state_message,
    build_working_context_message,
    is_launch_context_message,
    is_working_context_message,
    runtime_message_provenance,
    set_runtime_message_provenance,
)


class _FakeToolRegistry(StubToolNames):
    def is_skill(self, _tool_name: str) -> bool:
        return False

    def get_tool_info(self, name: str):  # type: ignore[no-untyped-def]
        return {
            "name": name, "description": name,
            "input_schema": {"type": "object", "properties": {}, "required": []},
        }

    def get_tool(self, tool_name: str):  # type: ignore[no-untyped-def]
        schema = SimpleNamespace(
            name=tool_name,
            effect_class="read_only",
            effect_replay_policy="read_only",
            dangerous=False,
            requires_auth=False,
            metadata={},
        )
        return SimpleNamespace(get_schema=lambda: schema)


class _MemoryToolRegistry(_FakeToolRegistry):
    def get_tool_info(self, tool_name: str):  # type: ignore[no-untyped-def]
        if tool_name != "memory_query":
            return None
        return MemoryQueryTool().get_info()


@pytest.mark.asyncio
@pytest.mark.parametrize("draft", ["## Draft agenda\nConfirm deployment and acceptance.", ""])
async def test_tool_call_draft_stays_with_the_call_without_adding_a_save_request(monkeypatch, draft) -> None:
    from unittest.mock import AsyncMock

    orchestrator = _build_orchestrator()
    state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Prepare an agenda", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["personal_task_update"],
        conversation_history=[],
    )
    state.model_context_port = SimpleNamespace(commit=AsyncMock())
    call = ToolCall(id="save", name="personal_task_update", arguments={})
    response = {
        "assistant_message": {"role": "assistant", "content": draft, "tool_calls": [
            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": "{}"}},
        ]},
        "tool_calls": [call],
    }
    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", AsyncMock(return_value=response))
    monkeypatch.setattr(orchestrator, "_execute_tool_call", AsyncMock(return_value=ToolCallResult(
        tool_call_id=call.id, tool_name=call.name, success=True, data={"saved": True},
    )))
    for name in ("_start_iteration_trace", "_complete_iteration_trace", "_emit_loop_event",
                 "_emit_tool_result", "_persist_tool_trace"):
        monkeypatch.setattr(orchestrator, name, AsyncMock())
    outcome = await orchestrator.step_executor.execute_step(
        state=state, user_message="Prepare an agenda", user_id="user", session_id="session",
        turn_id="turn", execution_preset="chat", execution_agent_id="chat:session", run_id="run",
    )
    assert outcome.status == "continue"
    assistant = next(message for message in state.messages if message.get("tool_calls"))
    assert assistant["content"] == draft
    assert state.messages[-2] == assistant
    assert state.messages[-1]["role"] == "tool"
    assert state.messages[-1]["tool_call_id"] == call.id
    assert state.model_context_port.commit.call_args.kwargs["messages"] == state.messages


def _build_orchestrator() -> FunctionCallingOrchestrator:
    return FunctionCallingOrchestrator(
        tool_registry=_FakeToolRegistry(),
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
        permission_gateway=AllowAllPermissionGateway(),
    )


@pytest.mark.asyncio
async def test_successful_mutation_allows_retrying_repaired_preconditions(monkeypatch) -> None:
    from unittest.mock import AsyncMock
    from magi.agent.execution.tool_effects import ToolEffectReplayPolicy
    from magi.agent.execution.tool_metadata import ToolCapabilityMetadata, ToolEffectClass

    host = _build_orchestrator()
    state = host.build_step_state(
        turn=UserTurnInput(text="Create the missing file and inspect it", attachments=[], user_id=None, session_id=None),
        system_prompt="system", selected_tools=[], conversation_history=[],
    )
    state.tools = [{"type": "function", "function": {"name": name}}
                   for name in ("file_read", "file_write")]
    read = ToolCall(id="read-1", name="file_read", arguments={"path": "new.txt"})
    write = ToolCall(id="write", name="file_write", arguments={"path": "new.txt", "content": "saved"})
    retry = ToolCall(id="read-2", name="file_read", arguments=dict(read.arguments))
    mutation = ToolCapabilityMetadata(
        name="file_write", effect_class=ToolEffectClass.LOCAL_WRITE,
        replay_policy=ToolEffectReplayPolicy.RECONCILABLE, permission_class="standard",
    )
    invoke = AsyncMock(side_effect=[
        ToolCallResult(tool_call_id=read.id, tool_name=read.name, success=False,
                       error="Missing file", error_code="FILE_NOT_FOUND", effect_metadata=ToolCapabilityMetadata(
                           "file_read", ToolEffectClass.READ_ONLY, ToolEffectReplayPolicy.READ_ONLY, "standard",
                       )),
        ToolCallResult(tool_call_id=write.id, tool_name=write.name, success=True,
                       data={"saved": True}, effect_metadata=mutation),
        ToolCallResult(tool_call_id=retry.id, tool_name=retry.name, success=True,
                       data={"content": "saved"}),
    ])
    monkeypatch.setattr(host, "_execute_tool_call", invoke)
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(side_effect=[
        {"tool_calls": [call]} for call in (read, write, retry)
    ]))
    for _ in range(3):
        outcome = await host.step_executor.execute_step(
            state=state, user_message="Create the missing file", user_id="user", session_id="session",
            run_id="run", turn_id="turn", execution_preset="chat", execution_agent_id="chat",
        )
    assert invoke.await_count == 3
    assert outcome.status == "continue"
    assert "saved" in state.messages[-1]["content"]
    assert not state.failed_tool_call_fingerprints


@pytest.mark.asyncio
async def test_unrelated_write_never_reopens_a_failed_write(monkeypatch):
    from unittest.mock import AsyncMock
    from magi.agent.execution.tool_effects import ToolEffectReplayPolicy
    from magi.agent.execution.tool_metadata import ToolCapabilityMetadata, ToolEffectClass

    host = _build_orchestrator()
    state = host.build_step_state(
        turn=UserTurnInput(text="Save two drafts"), system_prompt="system",
        selected_tools=[], conversation_history=[],
    )
    state.tools = [{"type": "function", "function": {"name": "file_write"}}]
    metadata = ToolCapabilityMetadata(
        "file_write", ToolEffectClass.LOCAL_WRITE, ToolEffectReplayPolicy.RECONCILABLE, "standard",
    )
    invoke = AsyncMock(side_effect=[
        ToolCallResult("1", "file_write", False, error_code="TIMEOUT", effect_metadata=metadata),
        ToolCallResult("2", "file_write", True, effect_metadata=metadata),
    ])
    monkeypatch.setattr(host, "_execute_tool_call", invoke)
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(side_effect=[
        {"tool_calls": [ToolCall(str(i), "file_write", {"path": path})]}
        for i, path in enumerate(("draft-a", "draft-b", "draft-a"), 1)
    ]))
    for _ in range(3):
        await host.step_executor.execute_step(
            state=state, user_message="Save", user_id="user", session_id="session",
            run_id="run", turn_id="turn", execution_preset="chat", execution_agent_id="chat",
        )
    assert invoke.await_count == 2
    assert state.tool_failures[-1]["error_code"] == "REPEATED_FAILED_TOOL_CALL"


@pytest.mark.asyncio
@pytest.mark.parametrize("effect,replay,error_code,terminal,retry_allowed", [
    ("read_only", "read_only", "TIMEOUT", False, True),
    ("read_only", "read_only", "NOT_FOUND", False, True),
    ("read_only", "read_only", "NOT_FOUND", True, False),
    ("read_only", "read_only", "PERMISSION_DENIED", False, False),
    ("local_write", "reconcilable", "NOT_FOUND", False, False),
    ("read_only", "read_only", "RATE_LIMITED", False, True),
    ("read_only", "read_only", "TIMEOUT", True, False),
    ("read_only", "read_only", "INVALID_PARAMETERS", False, False),
    ("local_write", "reconcilable", "TIMEOUT", False, False),
    ("unknown", "unknown", "TIMEOUT", False, False),
    (None, None, "TIMEOUT", False, False),
])
async def test_only_retryable_reads_can_repeat_failed_arguments(
    monkeypatch, effect, replay, error_code, terminal, retry_allowed,
) -> None:
    from unittest.mock import AsyncMock
    from magi.agent.execution.tool_effects import ToolEffectReplayPolicy
    from magi.agent.execution.tool_metadata import ToolCapabilityMetadata, ToolEffectClass

    host = _build_orchestrator()
    state = host.build_step_state(
        turn=UserTurnInput(text="Fetch a page", attachments=[], user_id=None, session_id=None),
        system_prompt="system", selected_tools=[], conversation_history=[],
    )
    state.tools = [
        {"type": "function", "function": {"name": name}}
        for name in ("web-fetch", "web-search")
    ]
    metadata = None if effect is None else ToolCapabilityMetadata(
        name="web-fetch", effect_class=ToolEffectClass(effect),
        replay_policy=ToolEffectReplayPolicy(replay), permission_class="standard",
    )
    invoke = AsyncMock(side_effect=[
        ToolCallResult(tool_call_id="call", tool_name="web-fetch", success=False,
                       error="Temporary failure", error_code=error_code,
                       data={"terminal": terminal}, effect_metadata=metadata),
        ToolCallResult(tool_call_id="call", tool_name="web-fetch", success=True,
                       data={"content": "recovered"}, effect_metadata=metadata),
    ])
    monkeypatch.setattr(host, "_execute_tool_call", invoke)
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(return_value={
        "tool_calls": [ToolCall(id="call", name="web-fetch", arguments={"url": "https://example.org"})],
    }))
    outcomes = []
    for _ in range(2):
        outcomes.append(await host.step_executor.execute_step(
            state=state, user_message="Fetch a page", user_id="user", session_id="session",
            run_id="run", turn_id="turn", execution_preset="chat", execution_agent_id="chat",
        ))
    assert invoke.await_count == (2 if retry_allowed else 1)
    assert outcomes[0].status == "continue"
    if retry_allowed:
        assert state.messages[-1]["role"] == "tool"
        assert "recovered" in state.messages[-1]["content"]
    else:
        assert state.tool_failures[-1]["error_code"] == "REPEATED_FAILED_TOOL_CALL"


@pytest.mark.asyncio
async def test_transient_read_retries_remain_bounded(monkeypatch) -> None:
    from unittest.mock import AsyncMock
    from magi.agent.execution.tool_effects import ToolEffectReplayPolicy
    from magi.agent.execution.tool_metadata import ToolCapabilityMetadata, ToolEffectClass

    host = _build_orchestrator()
    state = host.build_step_state(
        turn=UserTurnInput(text="Fetch", attachments=[], user_id=None, session_id=None),
        system_prompt="system", selected_tools=["web-fetch"], conversation_history=[],
    )
    invoke = AsyncMock(return_value=ToolCallResult(
        tool_call_id="call", tool_name="web-fetch", success=False, error="Timeout", error_code="TIMEOUT",
        effect_metadata=ToolCapabilityMetadata(
            name="web-fetch", effect_class=ToolEffectClass.READ_ONLY,
            replay_policy=ToolEffectReplayPolicy.READ_ONLY, permission_class="standard",
        ),
    ))
    monkeypatch.setattr(host, "_execute_tool_call", invoke)
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(return_value={
        "tool_calls": [ToolCall(id="call", name="web-fetch", arguments={})],
    }))
    for _ in range(7):
        outcome = await host.step_executor.execute_step(
            state=state, user_message="Fetch", user_id="user", session_id="session",
            run_id="run", turn_id="turn", execution_preset="chat", execution_agent_id="chat",
        )
    assert invoke.await_count == 7
    assert outcome.status == "continue"
    assert state.tool_progress.response == "finalize"


def test_build_step_state_does_not_duplicate_latest_user_message_from_history() -> None:
    orchestrator = _build_orchestrator()

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Inspect the repository.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[{"role": "user", "content": "Inspect the repository."}],
    )

    assert step_state.messages == [
        {
            "role": "user",
            "content": "Inspect the repository.",
        }
    ]
    assert sum(
        message.get("content") == "Inspect the repository."
        for message in step_state.messages
    ) == 1


def test_build_step_state_materializes_typed_context_before_current_user() -> None:
    orchestrator = _build_orchestrator()

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current", attachments=[], user_id=None, session_id=None),
        system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        runtime_world_state="date=2026-08-26 timezone=Asia/Shanghai",
        working_context="retrieved memory for this run",
        selected_tools=[],
        conversation_history=[
            {"role": "user", "content": "older"},
            {"role": "assistant", "content": "answer"},
        ],
    )

    assert step_state.effective_system_prompt == (
        f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}"
    )
    runtime_state = step_state.messages[-3]
    assert str(runtime_state["content"]).startswith("<runtime_world_state>\n")
    assert "date=2026-08-26" in str(runtime_state["content"])
    working_context = step_state.messages[-2]
    assert str(working_context["content"]).startswith("<working_context>\n")
    assert "retrieved memory for this run" in str(working_context["content"])
    assert str(working_context["content"]).endswith("\n</working_context>")
    assert step_state.messages[-1] == {"role": "user", "content": "current"}


def test_build_step_state_restores_missing_context_layers_for_existing_turn() -> None:
    orchestrator = _build_orchestrator()
    current = {"role": "user", "content": "current"}
    set_runtime_message_provenance(current, origin_turn_id="turn-current")

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current", attachments=[], user_id=None, session_id=None),
        system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        runtime_world_state="date=2026-08-29 timezone=Asia/Shanghai",
        working_context="fresh recall",
        ephemeral_context="launch reason",
        selected_tools=[],
        conversation_history=[current],
        current_turn_in_model_context=True,
        current_turn_id="turn-current",
    )

    assert len(step_state.messages) == 4
    assert str(step_state.messages[0]["content"]).startswith("<runtime_world_state>")
    assert is_working_context_message(step_state.messages[1])
    assert is_launch_context_message(step_state.messages[2])
    assert step_state.messages[3]["content"] == "current"
    assert runtime_message_provenance(step_state.messages[3])["origin_turn_id"] == (
        "turn-current"
    )


def test_build_step_state_replaces_dynamic_layers_without_reviving_launch_context() -> None:
    orchestrator = _build_orchestrator()
    current = {"role": "user", "content": "current"}
    set_runtime_message_provenance(current, origin_turn_id="turn-current")
    old_working = build_working_context_message("old recall")
    old_launch = build_launch_context_message("old launch")
    assert old_working is not None
    assert old_launch is not None

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current", attachments=[], user_id=None, session_id=None),
        system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        working_context="fresh recall",
        ephemeral_context="launch reason",
        selected_tools=[],
        conversation_history=[
            old_working,
            old_launch,
            current,
            {"role": "assistant", "content": "", "tool_calls": [{"id": "call-1"}]},
            {"role": "tool", "tool_call_id": "call-1", "content": "done"},
        ],
        current_turn_in_model_context=True,
        current_turn_id="turn-current",
    )

    working_messages = [
        message for message in step_state.messages if is_working_context_message(message)
    ]
    assert len(working_messages) == 1
    assert "fresh recall" in str(working_messages[0]["content"])
    assert not any(is_launch_context_message(message) for message in step_state.messages)
    assert step_state.messages.index(working_messages[0]) < step_state.messages.index(current)


def test_build_step_state_removes_stale_dynamic_layers_when_replacements_are_absent() -> None:
    orchestrator = _build_orchestrator()
    current = {"role": "user", "content": "current"}
    set_runtime_message_provenance(current, origin_turn_id="turn-current")
    old_working = build_working_context_message("old recall")
    old_launch = build_launch_context_message("old launch")
    assert old_working is not None
    assert old_launch is not None

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current", attachments=[], user_id=None, session_id=None),
        system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        selected_tools=[],
        conversation_history=[old_working, old_launch, current],
        current_turn_in_model_context=True,
        current_turn_id="turn-current",
    )

    assert not any(is_working_context_message(message) for message in step_state.messages)
    assert not any(is_launch_context_message(message) for message in step_state.messages)
    assert step_state.messages == [current]


def test_build_step_state_rejects_dynamic_system_tail() -> None:
    orchestrator = _build_orchestrator()

    with pytest.raises(ValueError, match="must not contain text after"):
        orchestrator.build_step_state(
            turn=UserTurnInput(
                text="current",
                attachments=[],
                user_id=None,
                session_id=None,
            ),
            system_prompt=f"stable\n{SYSTEM_PROMPT_CACHE_BOUNDARY}\ndynamic tail",
            selected_tools=[],
        )


def test_build_step_state_replaces_changed_runtime_world_state() -> None:
    orchestrator = _build_orchestrator()
    old_runtime_state = build_runtime_world_state_message(
        "date=2026-08-26 timezone=Asia/Shanghai"
    )
    assert old_runtime_state is not None

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current", attachments=[], user_id=None, session_id=None),
        system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        selected_tools=[],
        runtime_world_state="date=2026-08-27 timezone=Asia/Shanghai",
        conversation_history=[
            old_runtime_state,
            {"role": "user", "content": "older"},
            {"role": "assistant", "content": "answer"},
        ],
    )

    runtime_messages = [
        message
        for message in step_state.messages
        if str(message.get("content") or "").startswith("<runtime_world_state>")
    ]
    assert len(runtime_messages) == 1
    assert "date=2026-08-27" in str(runtime_messages[0]["content"])
    assert "date=2026-08-26" not in str(step_state.messages)


def test_build_step_state_deduplicates_unchanged_runtime_world_state() -> None:
    orchestrator = _build_orchestrator()
    runtime_state = build_runtime_world_state_message("date=2026-08-27 timezone=Asia/Shanghai")
    duplicate_runtime_state = build_runtime_world_state_message(
        "date=2026-08-27 timezone=Asia/Shanghai"
    )
    assert runtime_state is not None
    assert duplicate_runtime_state is not None

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current", attachments=[], user_id=None, session_id=None),
        system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        selected_tools=[],
        runtime_world_state="date=2026-08-27 timezone=Asia/Shanghai",
        working_context="fresh retrieval",
        conversation_history=[
            runtime_state,
            {"role": "user", "content": "older"},
            duplicate_runtime_state,
            {"role": "assistant", "content": "answer"},
        ],
    )

    runtime_messages = [
        message
        for message in step_state.messages
        if str(message.get("content") or "").startswith("<runtime_world_state>")
    ]
    assert runtime_messages == [duplicate_runtime_state]

    assert is_working_context_message(step_state.messages[-2])
    assert "fresh retrieval" in step_state.messages[-2]["content"]
    assert step_state.messages[-1] == {"role": "user", "content": "current"}


def test_checkpoint_resume_refreshes_dynamic_context_layers() -> None:
    orchestrator = _build_orchestrator()
    policy = ReasoningPolicy()
    old_runtime_state = build_runtime_world_state_message(
        "date=2026-08-26 timezone=Asia/Shanghai"
    )
    old_working_context = build_working_context_message("old recall")
    old_launch_context = build_launch_context_message("foreground launch")
    assert old_runtime_state is not None
    assert old_working_context is not None
    assert old_launch_context is not None
    checkpoint = AgentRunCheckpoint(
        user_id="user-1", session_id=None, turn_id=None,
        requires_authorization=False, allow_memory_lookup=True,
        run_id="run-resumed",
        messages=[
            old_runtime_state,
            old_working_context,
            old_launch_context,
            {"role": "user", "content": "inspect the repository"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "call-1", "name": "read_file"}],
            },
            {"role": "tool", "tool_call_id": "call-1", "content": "done"},
        ],
        effective_system_prompt=f"stable head\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
        iteration=1,
        reasoning_policy=policy,
        reasoning_state=ReasoningState.start(policy),
    )
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="", attachments=[], user_id=None, session_id=None),
        system_prompt=checkpoint.effective_system_prompt,
        selected_tools=[],
        user_id="user-1",
        checkpoint=checkpoint,
        runtime_world_state="date=2026-08-27 timezone=Asia/Shanghai",
        working_context="fresh recall",
        ephemeral_context="background resume",
    )

    step_state = orchestrator._loop_runner._build_initial_state(run_input)

    assert step_state.iteration == 1
    assert "date=2026-08-27" in str(step_state.messages)
    assert "date=2026-08-26" not in str(step_state.messages)
    assert "fresh recall" in str(step_state.messages)
    assert "old recall" not in str(step_state.messages)
    assert not any(is_launch_context_message(message) for message in step_state.messages)
    assert step_state.messages[-2:] == checkpoint.messages[-2:]


def test_prompt_history_preserves_assistant_tool_calls() -> None:
    orchestrator = _build_orchestrator()
    tool_call_message = {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "read", "arguments": "{}"},
            }
        ],
    }

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="continue", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=[],
        conversation_history=[
            {"role": "user", "content": "inspect"},
            tool_call_message,
            {"role": "tool", "tool_call_id": "call-1", "content": "result"},
        ],
    )

    assert step_state.messages[1] == tool_call_message
    assert step_state.messages[2]["tool_call_id"] == "call-1"


def test_build_step_state_keeps_complete_raw_tail_before_compaction() -> None:
    adapter = SimpleNamespace(model_name="small-model", provider_name="fake-provider")
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=_FakeToolRegistry(),
        active_model_provider=lambda: ResolvedModel(
            adapter=adapter,
            context=ModelContextProfile(
                provider_id="fake-provider",
                model_id="small-model",
                context_window=1_000,
                max_output_tokens=100,
            ),
        ),
    )
    old_question = "old question " + "x" * 1_800
    old_answer = "old answer " + "y" * 700

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="current question", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=[],
        conversation_history=[
            {"role": "user", "content": old_question},
            {"role": "assistant", "content": old_answer},
            {"role": "user", "content": "recent question"},
            {"role": "assistant", "content": "recent answer"},
        ],
        session_summary="summary before the raw tail",
        session_origin="session origin",
    )

    assert any(message.get("content") == old_question for message in step_state.messages)
    assert any(message.get("content") == old_answer for message in step_state.messages)
    assert step_state.messages[-1] == {"role": "user", "content": "current question"}


def test_build_tools_parameter_includes_array_items_schema_for_openai_tools() -> None:
    orchestrator = FunctionCallingOrchestrator(
        tool_registry=_MemoryToolRegistry(),
        llm_adapter=SimpleNamespace(model_name="fake-model", provider_name="fake-provider"),
    )

    tools = orchestrator._build_tools_parameter(["memory_query"])

    assert tools[0]["function"]["name"] == "memory_query"
    # ``summary_categories`` is one of the array-typed parameters MemoryQueryTool
    # still exposes — verify the OpenAI schema includes a string-typed `items`
    # entry plus a non-empty description.
    summary_categories_schema = tools[0]["function"]["parameters"]["properties"][
        "summary_categories"
    ]
    assert summary_categories_schema["type"] == "array"
    assert summary_categories_schema["items"] == {"type": "string"}
    assert isinstance(summary_categories_schema.get("description"), str)
    assert summary_categories_schema["description"]


def test_build_step_state_tracks_selected_tool_names() -> None:
    orchestrator = _build_orchestrator()

    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Inspect the repository.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query", "find-relevant-tools", "memory_query"],
        conversation_history=[],
    )

    assert step_state.selected_tool_names == ["memory_query", "find-relevant-tools"]


@pytest.mark.asyncio
async def test_execute_with_tools_drops_ephemeral_context_after_first_tool_loop(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    orchestrator.tool_registry = _MemoryToolRegistry()
    llm_message_snapshots: list[str] = []

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        llm_message_snapshots.append(json.dumps(kwargs["messages"], ensure_ascii=False))
        if len(llm_message_snapshots) == 1:
            return {
                "assistant_message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "memory_query", "arguments": "{}"},
                        }
                    ],
                },
                "tool_calls": [ToolCall(id="call_1", name="memory_query", arguments={})],
                "llm_trace": {"model": "fake-model"},
            }
        return {"content": "done", "llm_trace": {"model": "fake-model"}}

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={"items": ["memory hit"]},
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await run_agent(orchestrator,
        turn=UserTurnInput(text="Inspect the repository.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-ephemeral",
        intent="child_read_only",
        execution_agent_id="worker_1",
        ephemeral_context="large parent conversation snapshot",
        max_iterations=3,
    )

    assert outcome.status == "completed"
    assert len(llm_message_snapshots) == 2
    assert "large parent conversation snapshot" in llm_message_snapshots[0]
    assert "large parent conversation snapshot" not in llm_message_snapshots[1]
    assert "Inspect the repository." in llm_message_snapshots[1]
    first_messages = json.loads(llm_message_snapshots[0])
    assert first_messages[-1] == {
        "role": "user",
        "content": "Inspect the repository.",
    }
    assert "large parent conversation snapshot" in first_messages[-2]["content"]


@pytest.mark.asyncio
async def test_ephemeral_context_drop_survives_message_reindexing_after_compaction(
    monkeypatch,
) -> None:
    orchestrator = _build_orchestrator()
    state = orchestrator.build_step_state(
        turn=UserTurnInput(
            text="Inspect the repository.",
            attachments=[],
            user_id=None,
            session_id=None,
        ),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        working_context="base rules",
        ephemeral_context="large parent conversation snapshot",
    )
    assert any(is_launch_context_message(message) for message in state.messages)

    from magi.utils.model_context_messages import ModelContextItemKind, build_runtime_message
    state.messages[:] = [
        build_runtime_message(ModelContextItemKind.COMPACTION_SUMMARY, "[context truncated] Older messages removed."),
        *state.messages,
    ]

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)

    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    await orchestrator._drop_ephemeral_context(state)

    assert state.messages[0]["content"].startswith("[context truncated]")
    assert not any(is_launch_context_message(message) for message in state.messages)
    assert any(is_working_context_message(message) for message in state.messages)
    assert "large parent conversation snapshot" not in str(state.messages)


@pytest.mark.asyncio
async def test_step_executor_executes_one_llm_decision_and_one_tool_batch(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Inspect the repository.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[],
    )
    llm_calls: list[dict[str, object]] = []
    tool_calls: list[str] = []
    context_commits: list[list[str]] = []

    class _RecordingModelContextPort:
        async def commit(self, **kwargs):  # type: ignore[no-untyped-def]
            context_commits.append(
                [str(message.get("role") or "") for message in kwargs["messages"]]
            )

    step_state.model_context_port = _RecordingModelContextPort()  # type: ignore[assignment]
    step_state.model_context_turn_id = "turn-1"
    step_state.run_id = "run-1"

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        llm_calls.append(kwargs)
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "memory_query", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="call_1", name="memory_query", arguments={})],
            "llm_trace": {"model": "fake-model"},
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        tool_calls.append(tool_call.name)
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={"items": ["memory hit"]},
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Inspect the repository.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-1",
        execution_preset="repo_analysis",
        execution_agent_id="chat:s-chat",
        run_id="run-1",
    )

    assert outcome.status == "continue"
    assert outcome.iteration == 1
    assert len(llm_calls) == 1
    assert tool_calls == ["memory_query"]
    assert step_state.iteration == 1
    assert [message["role"] for message in step_state.messages] == [
        "user",
        "assistant",
        "tool",
    ]
    assert "Runtime expression policy" not in str(step_state.messages)
    assert context_commits == [
        ["user"],
        ["user", "assistant"],
        ["user", "assistant", "tool"],
    ]


@pytest.mark.asyncio
async def test_step_executor_returns_failure_to_the_model_as_an_observation(
    monkeypatch,
) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Search docs.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[],
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "content": "",
            "tool_calls": [
                ToolCall(
                    id="call_fail_1",
                    name="memory_query",
                    arguments={"query": "docs"},
                )
            ],
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_fail_1",
                        "type": "function",
                        "function": {
                            "name": "memory_query",
                            "arguments": '{"query": "docs"}',
                        },
                    }
                ],
            },
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=False,
            error="Temporary timeout",
            error_code="TIMEOUT",
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Search docs.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-1",
        execution_preset="chat",
        execution_agent_id="chat:s-chat",
        run_id="run-1",
    )

    assert outcome.status == "continue"
    assert [message["role"] for message in step_state.messages] == ["user", "assistant", "tool"]
    failure = step_state.messages[-1]
    assert failure["tool_call_id"] == "call_fail_1"
    assert json.loads(failure["content"])["error_code"] == "TIMEOUT"


@pytest.mark.asyncio
async def test_step_executor_serializes_tool_messages_without_ascii_escaping(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="我喜欢什么天气？", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[],
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_zh",
                        "type": "function",
                        "function": {"name": "memory_query", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="call_zh", name="memory_query", arguments={})],
            "llm_trace": {"model": "fake-model"},
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={
                "recall": {
                    "status": "found",
                    "summary": "用户喜欢下雨天",
                    "findings": [],
                    "insufficient_evidence": False,
                    "answering_hints": {},
                    "provenance": {"primary_count": 1, "source_layers": ["L2"]},
                },
                "debug": {"retrieval_trace": {"query_mode": "detail"}},
            },
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="我喜欢什么天气？",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-zh",
        execution_preset="chat",
        execution_agent_id="chat:s-chat",
        run_id="run-zh",
    )

    assert outcome.status == "continue"
    tool_message = next(
        message for message in reversed(step_state.messages) if message["role"] == "tool"
    )
    assert tool_message["role"] == "tool"
    assert "用户喜欢下雨天" in tool_message["content"]
    assert "\\u7528\\u6237" not in tool_message["content"]
    payload = json.loads(tool_message["content"])
    assert "用户喜欢下雨天" in payload["data"]["recall"]
    assert "debug" not in payload["data"]


@pytest.mark.asyncio
async def test_step_executor_appends_tools_recommended_by_find_relevant_tools(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    orchestrator.tool_registry = SimpleNamespace(
        exported_tool_name=StubToolNames.exported_tool_name,
        get_tool_info=lambda name: {
            "name": name, "description": f"{name} desc", "category": "test",
            "input_schema": {"type": "object", "properties": {}, "required": []},
        }
        if name in {"memory_query", "find-relevant-tools", "weather"}
        else None,
        requestable_names=lambda context: {"memory_query", "find-relevant-tools", "weather"},
        get_tool=_FakeToolRegistry().get_tool,
        is_skill=lambda _name: False,
    )
    monkeypatch.setattr(
        orchestrator,
        "_build_tools_parameter",
        lambda selected_tools: [  # type: ignore[no-untyped-call]
            {"type": "function", "function": {"name": tool_name}}
            for tool_name in selected_tools
        ],
    )
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="What was the weather there?", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query", "find-relevant-tools"],
        conversation_history=[],
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_find",
                        "type": "function",
                        "function": {"name": "find-relevant-tools", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="call_find", name="find-relevant-tools", arguments={})],
            "llm_trace": {"model": "fake-model"},
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={
                "recommendations": [{"name": "weather", "type": "tool"}],
                "recommended_tools": ["weather"],
            },
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="What was the weather there?",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-expand",
        execution_preset="chat",
        execution_agent_id="chat:s-chat",
        run_id="run-attach",
    )

    assert outcome.status == "continue"
    assert step_state.selected_tool_names == ["memory_query", "find-relevant-tools", "weather"]
    assert [tool["function"]["name"] for tool in step_state.tools] == [
        "memory_query",
        "find-relevant-tools",
        "weather",
    ]
    assert step_state.tool_expansion_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("grounding_enabled", [False, True])
async def test_step_executor_collects_attachments_and_conditionally_adds_grounding(
    monkeypatch, grounding_enabled
) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(
            text="Send the selected photos.", attachments=[], user_id=None, session_id=None
        ),
        system_prompt="system prompt",
        selected_tools=["prepare_chat_attachments"],
        conversation_history=[],
        allow_attachment_grounding=grounding_enabled,
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_attach",
                        "type": "function",
                        "function": {"name": "prepare_chat_attachments", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [
                ToolCall(id="call_attach", name="prepare_chat_attachments", arguments={})
            ],
            "llm_trace": {"model": "fake-model"},
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={
                "chat_attachments": [
                    {"attachment_id": "att-1", "kind": "image", "original_name": "one.jpg"}
                ]
            },
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Send the selected photos.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-attach",
        execution_preset="chat",
        execution_agent_id="chat:s-chat",
        run_id="run-payload",
    )

    assert outcome.status == "continue"
    assert step_state.chat_attachments == [
        {"attachment_id": "att-1", "kind": "image", "original_name": "one.jpg"}
    ]

    grounding_messages = [
        message
        for message in step_state.messages
        if "These prepared attachments will be sent with your response."
        in str(message.get("content", ""))
    ]
    assert len(grounding_messages) == int(grounding_enabled)
    if grounding_enabled:
        assert grounding_messages[0]["role"] == "user"


@pytest.mark.asyncio
async def test_step_executor_collects_assistant_message_payload_from_tool_results(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Send the selected photos.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[],
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_payload",
                        "type": "function",
                        "function": {"name": "memory_query", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="call_payload", name="memory_query", arguments={})],
            "llm_trace": {"model": "fake-model"},
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={
                "assistant_payload": {
                    "asset_refs": [
                        {"asset_ref_id": "photo-1", "event_id": "evt-1", "original_name": "hangzhou.jpg"}
                    ]
                }
            },
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Send the selected photos.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-payload",
        execution_preset="chat",
        execution_agent_id="chat:s-chat",
        run_id="run-payload",
    )

    assert outcome.status == "continue"
    assert step_state.message_payload == {
        "asset_refs": [
            {
                "asset_ref_id": "photo-1",
                "event_id": "evt-1",
                "original_name": "hangzhou.jpg",
            }
        ]
    }


@pytest.mark.asyncio
async def test_step_executor_collects_historical_recall_asset_refs_into_message_payload(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Send the recalled photo.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[],
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_payload",
                        "type": "function",
                        "function": {"name": "memory_query", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="call_payload", name="memory_query", arguments={})],
            "llm_trace": {"model": "fake-model"},
        }

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={
                "recall": {
                    "summary": "2022年9月2号傍晚在杭州拍了一张照片。",
                    "asset_refs": [
                        {
                            "asset_ref_id": "asset-1",
                            "event_id": "evt-1",
                            "original_name": "hangzhou.jpg",
                            "resolver_tool": "photo_library_resolve_photo_refs",
                        }
                    ],
                }
            },
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Send the recalled photo.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-memory-payload",
        execution_preset="chat",
        execution_agent_id="chat:s-chat",
        run_id="run-memory-payload",
    )

    assert outcome.status == "continue"
    assert step_state.message_payload == {
        "asset_refs": [
            {
                "asset_ref_id": "asset-1",
                "event_id": "evt-1",
                "original_name": "hangzhou.jpg",
                "resolver_tool": "photo_library_resolve_photo_refs",
            }
        ]
    }


@pytest.mark.asyncio
async def test_step_executor_returns_control_after_one_step_until_called_again(monkeypatch) -> None:
    orchestrator = _build_orchestrator()
    step_state = orchestrator.build_step_state(
        turn=UserTurnInput(text="Inspect the repository.", attachments=[], user_id=None, session_id=None),
        system_prompt="system prompt",
        selected_tools=["memory_query"],
        conversation_history=[],
    )
    llm_responses = [
        {
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "memory_query", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="call_1", name="memory_query", arguments={})],
            "llm_trace": {"model": "fake-model"},
        },
        {
            "content": "Here is the final answer.",
            "llm_trace": {"model": "fake-model"},
        },
    ]

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return llm_responses.pop(0)

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={"items": ["memory hit"]},
            execution_time=0.01,
        )

    async def _noop_async(*args, **kwargs):  # type: ignore[no-untyped-def]
        _ = (args, kwargs)
        return None

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)
    monkeypatch.setattr(orchestrator, "_start_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_complete_iteration_trace", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_loop_event", _noop_async)
    monkeypatch.setattr(orchestrator, "_emit_tool_result", _noop_async)
    monkeypatch.setattr(orchestrator, "_persist_tool_trace", _noop_async)

    first_outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Inspect the repository.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-1",
        execution_preset="repo_analysis",
        execution_agent_id="chat:s-chat",
        run_id="run-1",
    )
    second_outcome = await orchestrator.step_executor.execute_step(
        state=step_state,
        user_message="Inspect the repository.",
        user_id="u-chat",
        session_id="s-chat",
        turn_id="turn-1",
        execution_preset="repo_analysis",
        execution_agent_id="chat:s-chat",
        run_id="run-1",
    )

    assert first_outcome.status == "continue"
    assert second_outcome.status == "completed"
    assert second_outcome.content == "Here is the final answer."
    assert step_state.iteration == 2


@pytest.mark.parametrize("error_code", [
    "NO_PROVIDERS_CONFIGURED", "PROVIDER_CHALLENGE", "PROVIDER_NOT_CONFIGURED",
])
@pytest.mark.parametrize("alternative_available", [False, True])
def test_provider_failure_replans_when_another_tool_is_available(
    error_code: str, alternative_available: bool,
) -> None:
    orchestrator = _build_orchestrator()

    results = [
        ToolCallResult(
            tool_call_id="call_1",
            tool_name="weather",
            success=False,
            error="API key not configured",
            error_code=error_code,
            execution_time=0.01,
        )
    ]
    available_tools = [
        {"type": "function", "function": {"name": "weather"}},
    ]
    if alternative_available:
        available_tools.append({"type": "function", "function": {"name": "web-search"}})

    allowed = orchestrator._should_allow_replan_after_failed_iteration(
        results,
        available_tools=available_tools,
    )
    assert allowed is alternative_available


@pytest.mark.parametrize("untried_available", [False, True])
def test_target_denial_still_allows_a_different_target(untried_available) -> None:
    orchestrator = _build_orchestrator()

    results = [
        ToolCallResult(
            tool_call_id="call_1",
            tool_name="weather",
            success=False,
            error="Access denied for this target",
            error_code="ACCESS_DENIED",
            execution_time=0.01,
        )
    ]
    available_tools = [
        {"type": "function", "function": {"name": "weather"}},
    ]

    if untried_available:
        available_tools.append({"type": "function", "function": {"name": "web-search"}})

    allowed = orchestrator._should_allow_replan_after_failed_iteration(
        results,
        available_tools=available_tools,
    )
    assert allowed is True


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", [
    "NO_PROVIDERS_CONFIGURED", "PROVIDER_CHALLENGE", "PROVIDER_NOT_CONFIGURED",
])
async def test_provider_failure_suppresses_only_failed_tool_and_allows_fetch(
    monkeypatch, error_code: str,
) -> None:
    from unittest.mock import AsyncMock

    host = _build_orchestrator()
    def schemas(names):
        return [{"type": "function", "function": {"name": name}} for name in names]
    monkeypatch.setattr(host, "_build_tools_parameter", schemas)
    state = host.build_step_state(
        turn=UserTurnInput(text="Read the official site", attachments=[], user_id=None, session_id=None),
        system_prompt="system", selected_tools=["web-search", "web-fetch"], conversation_history=[],
    )
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(side_effect=[
        {"tool_calls": [ToolCall(id="search", name="web-search", arguments={"query": "official site"})]},
        {"tool_calls": [ToolCall(id="fetch", name="web-fetch", arguments={"url": "https://example.org"})]},
    ]))
    invoke = AsyncMock(side_effect=[
        ToolCallResult(tool_call_id="search", tool_name="web-search", success=False,
                       error="Search provider unavailable", error_code=error_code),
        ToolCallResult(tool_call_id="fetch", tool_name="web-fetch", success=True,
                       data={"content": "Official page"}),
    ])
    monkeypatch.setattr(host, "_execute_tool_call", invoke)

    for _ in range(2):
        outcome = await host.step_executor.execute_step(
            state=state, user_message="Read the official site", user_id="user", session_id="session",
            run_id="run", turn_id="turn", execution_preset="chat", execution_agent_id="chat",
        )
        assert outcome.status == "continue"

    assert state.suppressed_tool_names == {"web-search"}
    assert state.selected_tool_names == ["web-fetch"]
    assert [call.kwargs["tool_call"].name for call in invoke.await_args_list] == ["web-search", "web-fetch"]
