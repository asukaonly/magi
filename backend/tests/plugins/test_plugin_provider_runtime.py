from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.providers import (
    ExternalAgentEvent,
    ExternalAgentRequest,
    ExternalAgentResult,
    ModelEvent,
    ModelRequest,
    ModelResult,
    ProviderToolCall,
    ProviderUsage,
)
from magi_plugin_sdk.runtime import PluginConnection

from magi.llm.factory import create_llm_adapter, create_scenario_llm_pool
from magi.config import AppConfig
from magi.config.models import LLMSelectionSettings, LLMScenario
from magi.llm.provider_bridge import LLMProviderBridge
from magi.llm.provider_bridge.tool_protocol import UnexpectedToolCallError
from magi.plugins.providers import PluginProviderRegistry
from magi.tools.code_agent.adapters.base import CancelToken
from magi.tools.code_agent.settings import CodeAgentSettings
from magi.tools.code_agent.contracts import DelegateRequest
from magi.tools.code_agent.service import CodeAgentService


@pytest.fixture
def providers():
    connections = {
        "account": PluginConnection(
            connection_id="account", plugin_id="test", display_name="Test", enabled=True
        )
    }
    return PluginProviderRegistry(get_connection=connections.get), connections


class ModelProvider:
    def __init__(self):
        self.requests = []
        self.closed = 0
        self.result = ModelResult(
            content="Hello",
            tool_calls=[
                ProviderToolCall(id="call1", name="lookup", arguments={"query": "test"})
            ],
            usage=ProviderUsage(input_tokens=10, output_tokens=2, total_tokens=12),
        )

    async def invoke(self, request):
        assert isinstance(request, ModelRequest)
        self.requests.append(request)
        return self.result

    async def stream(self, request):
        assert isinstance(request, ModelRequest)
        self.requests.append(request)
        try:
            yield ModelEvent(kind="text", delta="Hello")
            for call in self.result.tool_calls:
                yield ModelEvent(kind="tool_call", tool_call=call)
            yield ModelEvent(kind="completed", result=self.result)
        finally:
            self.closed += 1


@pytest.mark.asyncio
async def test_factory_and_actual_bridge_preserve_sdk_tool_calls_and_streams(providers):
    registry, _ = providers
    provider = ModelProvider()
    dispose = registry.register(
        plugin_id="test",
        connection_id="account",
        kind="model",
        provider_id="account:model",
        implementation=provider,
    )
    adapter = create_llm_adapter(
        provider_type="account:model",
        api_key="",
        model="test-model",
        provider_registry=registry,
    )
    bridge = LLMProviderBridge(adapter)
    response = await bridge.chat_with_tools(
        "System",
        [{"role": "user", "content": "Question"}],
        [{"name": "lookup", "input_schema": {"type": "object"}}],
    )
    assert response.tool_calls[0].arguments == {"query": "test"}
    assert response.usage.total_tokens == 12
    assert provider.requests[0].identity.connection_id == "account"
    assert provider.requests[0].identity.principal_id == "local_user"
    assert provider.requests[0].messages[0]["role"] == "system"
    streamed = await adapter.stream_tool_response(
        messages=[{"role": "user", "content": "Question"}],
        tools=[{"name": "lookup", "input_schema": {"type": "object"}}],
    )
    assert (
        streamed.has_tool_calls
        and streamed.provider_response.tool_calls[0].name == "lookup"
    )
    with pytest.raises(UnexpectedToolCallError) as caught:
        async for _ in bridge.chat_response_stream("", [{"role": "user", "content": "Question"}]):
            pass
    assert caught.value.usage.total_tokens == 12
    provider.result = provider.result.model_copy(update={"tool_calls": []})
    events = [
        event
        async for event in bridge.chat_response_stream(
            "", [{"role": "user", "content": "Question"}]
        )
    ]
    assert [event.text for event in events if event.kind == "text_delta"] == ["Hello"]
    assert [event.kind for event in events].count("done") == 1
    assert provider.closed == 3
    dispose()
    with pytest.raises(RuntimeError, match="revoked"):
        await adapter.chat([{"role": "user", "content": "Again"}])


@pytest.mark.asyncio
async def test_model_stream_deadline_closes_worker_stream(providers):
    registry, _ = providers
    closed = asyncio.Event()

    class Slow(ModelProvider):
        async def stream(self, request):
            try:
                await asyncio.Event().wait()
                yield ModelEvent(kind="completed", result=self.result)
            finally:
                closed.set()

    registry.register(
        plugin_id="test",
        connection_id="account",
        kind="model",
        provider_id="slow",
        implementation=Slow(),
    )
    adapter = create_llm_adapter(
        provider_type="slow", api_key="", model="test", provider_registry=registry
    )
    with pytest.raises(asyncio.TimeoutError):
        await adapter.stream_tool_response(messages=[], timeout_seconds=0.01)
    assert closed.is_set()


def test_provider_owner_disposal_and_revocation_are_live(providers):
    registry, connections = providers
    provider = ModelProvider()
    dispose = registry.register(
        plugin_id="test",
        connection_id="account",
        kind="model",
        provider_id="model",
        implementation=provider,
    )
    with pytest.raises(ValueError, match="already registered"):
        registry.register(
            plugin_id="test",
            connection_id="account",
            kind="model",
            provider_id="model",
            implementation=ModelProvider(),
        )
    dispose()
    registry.register(
        plugin_id="test",
        connection_id="account",
        kind="model",
        provider_id="model",
        implementation=provider,
    )
    dispose()
    assert registry.get("model", "model") is provider
    connections["account"] = connections["account"].model_copy(
        update={"enabled": False}
    )
    assert registry.names("model") == []


@pytest.mark.asyncio
async def test_persisted_selection_resolves_plugin_provider_without_native_credentials(
    providers,
):
    registry, connections = providers
    provider = ModelProvider()
    registry.register(
        plugin_id="test",
        connection_id="account",
        kind="model",
        provider_id="account:model",
        implementation=provider,
    )
    config = AppConfig()
    config.llm.selections["core"] = LLMSelectionSettings(
        provider_id="account:model", model="test-model"
    )
    pool = create_scenario_llm_pool(config, provider_registry=registry)
    with pytest.raises(UnexpectedToolCallError):
        await pool.get(LLMScenario.CORE).chat([])
    provider.result = provider.result.model_copy(update={"tool_calls": []})
    assert await pool.get(LLMScenario.CORE).chat([]) == "Hello"
    config.llm.selections["embedding"] = config.llm.selections["core"]
    with pytest.raises(ValueError, match="embeddings"):
        pool.get(LLMScenario.EMBEDDING)
    connections["account"] = connections["account"].model_copy(
        update={"enabled": False}
    )
    with pytest.raises(ValueError, match="unknown provider"):
        pool.get(LLMScenario.CORE)


@pytest.mark.asyncio
async def test_external_agent_service_resolves_sdk_adapter_and_cancels(
    providers, tmp_path
):
    registry, _ = providers
    started, closed = asyncio.Event(), asyncio.Event()

    class Agent:
        async def invoke(self, request):
            return ExternalAgentResult(status="succeeded", summary="Done")

        async def stream(self, request):
            assert isinstance(request, ExternalAgentRequest)
            assert request.identity.connection_id == "account"
            try:
                yield ExternalAgentEvent(
                    kind="assistant_text", payload={"text": "Working"}
                )
                started.set()
                await asyncio.Event().wait()
            finally:
                closed.set()

    registry.register(
        plugin_id="test",
        connection_id="account",
        kind="external_agent",
        provider_id="account:coder",
        implementation=Agent(),
    )
    req = DelegateRequest(
        delegation_id="a" * 32,
        session_id="session1",
        turn_id="turn1",
        adapter="account:coder",
        prompt="Work",
        workspace_root=str(tmp_path),
        settings=CodeAgentSettings(enabled=True),
        timeout_s=10,
    )
    from magi.tools.delegation_context import bind_external_agent

    selected = registry.select("external_agent", req.adapter)
    service = CodeAgentService(external_adapter=bind_external_agent(selected, req, trigger="model"))
    adapter, binary, error = service._resolve_adapter(req)
    assert error is None
    token, emit = CancelToken(), AsyncMock()
    task = asyncio.create_task(
        adapter.run(
            req,
            cwd=tmp_path,
            stdout_path=tmp_path / "stdout",
            stderr_path=tmp_path / "stderr",
            on_event=emit,
            cancel_token=token,
            binary_path=binary,
        )
    )
    await started.wait()
    token.cancel()
    result = await asyncio.wait_for(task, 1)
    assert result.cancelled and closed.is_set()
    assert emit.await_args.args[0].kind == "assistant_text"


@pytest.mark.asyncio
async def test_truncated_plugin_stream_never_announces_completed_tool(providers):
    from magi.llm.output_limit import OutputLimitReached

    registry, _ = providers
    provider = ModelProvider()
    provider.result = provider.result.model_copy(update={"finish_reason": "length"})
    registry.register(plugin_id="test", connection_id="account", kind="model",
                      provider_id="limited", implementation=provider)
    adapter = create_llm_adapter(provider_type="limited", api_key="", model="test",
                                 provider_registry=registry)
    emitted = []
    with pytest.raises(OutputLimitReached):
        async for event in adapter.stream_response(messages=[]):
            emitted.append(event)
    assert not any(event.kind in {"tool_call_end", "done"} for event in emitted)
    assert provider.closed == 1
    with pytest.raises(OutputLimitReached):
        await LLMProviderBridge(adapter).chat_response("system", [])

@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["bridge", "chat", "generate"])
async def test_early_close_releases_plugin_stream_immediately(providers, entry):
    registry, _ = providers
    provider = ModelProvider()
    registry.register(
        plugin_id="test", connection_id="account", kind="model", provider_id="preview", implementation=provider,
    )
    adapter = create_llm_adapter(provider_type="preview", api_key="", model="test", provider_registry=registry)
    if entry == "bridge":
        stream = LLMProviderBridge(adapter).chat_response_stream("system", [])
        assert (await anext(stream)).kind == "text_delta"
    else:
        stream = adapter.chat_stream([]) if entry == "chat" else adapter.generate_stream("test")
        assert await anext(stream) == "Hello"
    await stream.aclose()
    assert provider.closed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("tools", [False, True])
async def test_abandoned_plugin_action_cannot_publish_success(providers, tools):
    registry, _ = providers

    class Inconsistent(ModelProvider):
        async def stream(self, request):
            yield ModelEvent(kind="tool_call", tool_call=self.result.tool_calls[0])
            yield ModelEvent(kind="completed", result=self.result.model_copy(update={"tool_calls": []}))

    registry.register(
        plugin_id="test", connection_id="account", kind="model", provider_id="partial", implementation=Inconsistent(),
    )
    adapter = create_llm_adapter(provider_type="partial", api_key="", model="test", provider_registry=registry)
    bridge = LLMProviderBridge(adapter)
    with pytest.raises(UnexpectedToolCallError) as caught:
        if tools:
            await bridge.chat_with_tools_stream("system", [], [{"name": "lookup"}])
        else:
            async for _ in bridge.chat_response_stream("system", []):
                pass
    assert caught.value.usage.total_tokens == 12
