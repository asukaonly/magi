"""Exercise late authorization on the actual provider dispatch paths."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agent.agent_run_helpers import run_agent
from _shared.tool_catalog import tool_catalog

from magi.agent.execution.function_calling import FunctionCallingOrchestrator
from magi.agent.turn_input import UserTurnInput
from magi.llm.concurrency_limiter import LLMConcurrencyLimiter
from magi.llm.model_context import ResolvedModel, unknown_model_context


@pytest.mark.asyncio
@pytest.mark.parametrize("stream, tools", [(True, True), (False, True), (True, False), (False, False)])
@pytest.mark.parametrize("switch", [True, False])
async def test_run_reauthorizes_after_queue_and_never_shares_the_check(
    monkeypatch, stream, tools, switch,
):
    def adapter():
        return SimpleNamespace(
            model_name="test", provider_name="test", is_plugin_provider=True,
            invoke_response=AsyncMock(), stream_response=AsyncMock(), stream_tool_response=AsyncMock(),
        )

    initial, other = adapter(), adapter()
    host = FunctionCallingOrchestrator(
        tool_registry=SimpleNamespace(), llm_adapter=initial,
        active_model_provider=(lambda: ResolvedModel(other, unknown_model_context(other))) if switch else None,
    )
    original = host.provider_bridge
    calls = []
    limiter = LLMConcurrencyLimiter.limit

    @asynccontextmanager
    async def queue(self, *args, **kwargs):
        async with limiter(self, *args, **kwargs):
            calls.append("withdrawn")
            yield

    async def authorize():
        assert calls[-1] == "withdrawn"
        calls.append("blocked")
        raise RuntimeError("Source withdrawn")

    async def call(request, *, control):
        assert host._resolve_llm() is (other if switch else initial)
        bridge = host.provider_bridge
        assert bridge is not None and bridge is not original
        kwargs = dict(system_prompt="system", messages=[{"role": "user", "content": "old quote"}])
        if tools:
            invoke = bridge.chat_with_tools_stream if stream else bridge.chat_with_tools
            await invoke(tools=tool_catalog("read"), **kwargs)
        elif stream:
            await anext(bridge.chat_response_stream(**kwargs))
        else:
            await bridge.chat_response(**kwargs)

    monkeypatch.setattr(LLMConcurrencyLimiter, "limit", queue)
    monkeypatch.setattr(host._loop_runner, "run", call)
    with pytest.raises(RuntimeError, match="Source withdrawn"):
        await run_agent(
            host, system_prompt="system", user_id="owner", session_id="s", selected_tools=[], before_dispatch=authorize,
            turn=UserTurnInput(text="hi", attachments=[], user_id="owner", session_id="s"),
        )
    assert calls == ["withdrawn", "blocked"]
    assert host.provider_bridge is original
    for client in (initial, other):
        client.invoke_response.assert_not_called()
        client.stream_response.assert_not_called()
        client.stream_tool_response.assert_not_called()


@pytest.mark.parametrize("user,session", [("other", "s"), ("owner", "another"), ("owner", None)])
def test_mismatched_input_identity_is_rejected_before_dispatch(user, session):
    from magi.agent.execution.function_calling.run_input import AgentRunRequest

    with pytest.raises(PermissionError, match="identity"):
        AgentRunRequest.headless(
            turn=UserTurnInput(text="private", user_id="owner", session_id="s"),
            selected_tools=[], user_id=user, session_id=session,
        )
