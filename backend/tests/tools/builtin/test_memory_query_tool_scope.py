"""Private chat history never travels with a memory search."""

from __future__ import annotations

import pytest
from unittest.mock import AsyncMock

from _shared.capability_tools import invoke_tool
from magi.agent.execution.instructions import RunInstructions
from magi.core.tool_capabilities import ToolCapabilities
from _shared.personal_retrieval import memory_query_port, personal_port


def _make_context(fake_mq, **kwargs):
    from magi.core.tool_context import ToolExecutionContext
    caps = ToolCapabilities(memory_query=fake_mq, personal_retrieval=personal_port(fake_mq))
    return ToolExecutionContext(agent_id="agent-1", capabilities=caps, **kwargs)


@pytest.fixture
def query_runtime(monkeypatch):
    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.agent.execution.function_calling import FunctionCallingOrchestrator
    from magi.tools.registry import ToolRegistry
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool
    from magi.memory.hybrid_retrieval.models import RetrievalPayload

    mq = memory_query_port(RetrievalPayload())
    registry = ToolRegistry()
    registry.register(MemoryQueryTool)
    monkeypatch.setattr(
        "magi.agent.execution.function_calling._registered_tool_execution.build_tool_capabilities",
        lambda: ToolCapabilities(memory_query=mq, personal_retrieval=personal_port(mq)),
    )
    monkeypatch.setattr("magi.events.tracing.resolve_event_bus", lambda: None)
    runtime = FunctionCallingOrchestrator(
        tool_registry=registry, permission_gateway=AllowAllPermissionGateway()
    )
    return runtime, mq


async def _dispatch_query(query_runtime, tmp_path, recent):
    from copy import deepcopy
    from magi.agent.execution.function_calling import ToolCall

    runtime, mq = query_runtime
    arguments = {"query": "当时我说了什么", "query_mode": "exact_fact"}
    original = deepcopy(recent)
    result = await runtime._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="recall-call", name="memory_query", arguments=arguments),
        user_id="u1",
        session_id="s1",
        turn_id="t1",
        execution_preset="chat",
        execution_agent_id="chat:u1",
        execution_workspace=str(tmp_path),
        run_id="r1",
        recent_messages=recent,
        allow_memory_lookup=True,
    )
    assert result.success is True, result.error
    mq.query.assert_awaited_once()
    assert arguments == {"query": "当时我说了什么", "query_mode": "exact_fact"}
    assert recent == original
    return mq.query.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["conversation_context", "recall_dialogue", "user_id", "session_id", "domains"])
async def test_memory_query_rejects_undeclared_selectors(field):
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    mq = memory_query_port()
    result = await invoke_tool(
        MemoryQueryTool(),
        {"query": "当时我说什么", field: [{"role": "user", "content": "fabricated", "timestamp": 1.0}]},
        _make_context(mq, env_vars={"user_id": "u1"}),
    )
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
    mq.build_query.assert_not_called()
    mq.query.assert_not_awaited()


@pytest.mark.asyncio
async def test_host_anchors_stay_out_of_both_tool_hooks(query_runtime, tmp_path, monkeypatch):
    from magi.hooks.dispatch import dispatch_hook

    hooks = AsyncMock(wraps=dispatch_hook)
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", hooks)
    request = await _dispatch_query(query_runtime, tmp_path, [
        {"role": "user", "content": "private anchor"},
        {"role": "user", "content": "当时我说了什么"},
    ])
    assert "private anchor" not in repr(request)
    assert not hasattr(request, "conversation_context")
    assert hooks.await_count == 2
    for call in hooks.await_args_list:
        assert call.kwargs["arguments"] == {"query": "当时我说了什么", "query_mode": "exact_fact"}
        assert "private anchor" not in str(call.kwargs)


@pytest.mark.asyncio
async def test_reply_expansion_requires_an_existing_original():
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    tool = MemoryQueryTool()
    parameters = {"query": "What did you say?", "read_reply": True}
    assert not (await tool.validate_parameters(parameters))[0]
    assert (await tool.validate_parameters({**parameters, "read_event_id": "ref"}))[0]


@pytest.mark.asyncio
async def test_memory_query_executes_without_query_mode():
    """Tool must not crash when parameters dict omits query_mode."""
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    tool = MemoryQueryTool()
    fake_mq2 = memory_query_port()
    result = await invoke_tool(tool,
        parameters={"query": "who is asuka"},  # NO query_mode
        context=_make_context(
            fake_mq2,
            workspace="/tmp",
            env_vars={"user_id": "u1", "session_id": ""},
            permissions=[],
        ),
    )

    assert result.success is True
    call = fake_mq2.query.await_args
    request = call.args[0] if call.args else call.kwargs["request"]
    assert request.query_mode is None
