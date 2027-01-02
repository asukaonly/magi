"""
Tests for provider bridge normalization and provider-specific parameters.
"""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from _shared.tool_catalog import tool_catalog
from magi.config.models import (
    LLMConcurrencyOverrideSettings,
    LLMProviderSettings,
    LLMSelectionSettings,
    LLMSettings,
    ThinkingDepth,
)
from magi.llm.base import LLMAdapter
from magi.llm.anthropic import AnthropicAdapter
from magi.core.model_priority import LLMRequestPriority, effective_model_priority, model_priority_scope
from magi.llm.openai import OpenAIAdapter
from magi.llm.provider_bridge import LLMProviderBridge, ProviderToolCall
from magi.llm.provider_bridge.previews import with_trace_previews


class DummyLLMAdapter(LLMAdapter):
    """Minimal adapter stub for bridge tests."""

    def __init__(
        self,
        model: str = "test-model",
        provider: str = "openai",
        client: Any = None,
        base_url: Optional[str] = None,
        provider_instance_id: Optional[str] = None,
        provider_plan: Optional[str] = None,
    ):
        self._model = model
        self._provider = provider
        self._client = client
        self._base_url = base_url
        self._provider_instance_id = provider_instance_id
        self._provider_plan = provider_plan
        self.chat_kwargs: Dict[str, Any] = {}

    async def generate(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        return "generated"

    async def generate_stream(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        if False:
            yield ""

    async def chat(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        self.chat_kwargs = {
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            **kwargs,
        }
        return "chat-ok"

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        if False:
            yield ""

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def base_url(self) -> Optional[str]:
        return self._base_url

    @property
    def provider_instance_id(self) -> Optional[str]:
        return self._provider_instance_id

    @property
    def provider_plan(self) -> Optional[str]:
        return self._provider_plan


class DummyOpenAIClient:
    def __init__(self, response: Any):
        self.response = response
        self.kwargs: Dict[str, Any] = {}
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create),
        )

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


class DummyAnthropicMessagesClient:
    def __init__(self, response: Any):
        self.response = response
        self.kwargs: Dict[str, Any] = {}

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


class RecordingConcurrencyLimiter:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run_with_limit(  # type: ignore[no-untyped-def]
        self,
        key: str,
        operation,
        *,
        limit: int | None = None,
        priority: LLMRequestPriority | str | int | None = None,
    ):
        self.calls.append({"key": key, "limit": limit, "priority": priority})
        return await operation()

    @asynccontextmanager
    async def limit(  # type: ignore[no-untyped-def]
        self,
        key: str,
        *,
        limit: int | None = None,
        priority: LLMRequestPriority | str | int | None = None,
    ):
        self.calls.append({"key": key, "limit": limit, "priority": priority})
        yield


def _build_test_llm_config(*, override_limit: int | None = None):
    llm_settings = LLMSettings(
        providers={
            "openai": LLMProviderSettings(
                enabled=True,
                provider_type="openai",
                display_name="OpenAI",
                api_key="sk-test",
                base_url="https://api.openai.com/v1",
            )
        },
        selections={
            "auxiliary": LLMSelectionSettings(provider_id="openai", model="gpt-5.2"),
            "core": LLMSelectionSettings(provider_id="openai", model="gpt-5.2"),
            "embedding": LLMSelectionSettings(provider_id="openai", model="text-embedding-3-small"),
        },
    )
    if override_limit is not None:
        llm_settings.model_runtime_overrides[
            "openai::openai::api::api.openai.com::gpt-5.2::chat"
        ] = (
            LLMConcurrencyOverrideSettings(max_concurrency=override_limit)
        )
    return SimpleNamespace(
        llm=llm_settings
    )


@pytest.mark.asyncio
async def test_openai_tool_call_parsing_and_assistant_message():
    message = SimpleNamespace(
        content="",
        tool_calls=[
            SimpleNamespace(
                id="call_1",
                function=SimpleNamespace(
                    name="file_read",
                    arguments='{"path":"README.md"}',
                ),
            )
        ],
    )
    response = SimpleNamespace(choices=[SimpleNamespace(message=message)])
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(provider="openai", client=client)
    bridge = LLMProviderBridge(llm)

    result = await bridge.chat_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "read"}],
        tools=[{"type": "function", "function": {"name": "file_read"}}],
    )

    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "file_read"
    assert result.tool_calls[0].arguments["path"] == "README.md"
    assert result.assistant_message is not None
    assert result.assistant_message["role"] == "assistant"
    assert result.assistant_message["tool_calls"][0]["id"] == "call_1"


def test_trace_preview_describes_tool_call_response_without_text() -> None:
    context = with_trace_previews(
        None,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": "search coffee machines"},
            {"type": "text", "text": {"secret": "PRIVATE"}},
            {"type": "tool_use", "input": {"secret": "PRIVATE"}},
            {"type": "thinking", "thinking": "PRIVATE"},
        ]}],
        response_text="",
        tool_calls=[ProviderToolCall(id="call_1", name="web-search", arguments={"query": "PRIVATE"})],
    )

    assert context["request_preview"] == "search coffee machines"
    assert context["response_preview"] == "Requested tools: web-search"
    assert "PRIVATE" not in str(context)


@pytest.mark.asyncio
async def test_openai_chat_response_converts_generic_image_blocks() -> None:
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="done"), finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
    )
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(provider="openai", client=client)
    bridge = LLMProviderBridge(llm)

    await bridge.chat_response(
        system_prompt="sys",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "describe this image"},
                    {"type": "image", "mime_type": "image/png", "data": "ZmFrZS1pbWFnZQ=="},
                ],
            }
        ],
    )

    sent_content = client.kwargs["messages"][1]["content"]
    assert sent_content[0] == {"type": "text", "text": "describe this image"}
    assert sent_content[1]["type"] == "image_url"
    assert sent_content[1]["image_url"]["url"] == "data:image/png;base64,ZmFrZS1pbWFnZQ=="


@pytest.mark.asyncio
async def test_anthropic_path_converts_tool_result_messages():
    tool_block = SimpleNamespace(
        type="tool_use", id="toolu_1", name="bash", input={"command": "ls"}
    )
    text_block = SimpleNamespace(type="text", text="done")
    response = SimpleNamespace(content=[tool_block, text_block])
    messages_client = DummyAnthropicMessagesClient(response=response)
    llm = DummyLLMAdapter(
        provider="anthropic",
        client=SimpleNamespace(messages=messages_client),
    )
    bridge = LLMProviderBridge(llm)
    bridge.is_anthropic = lambda: True

    result = await bridge.chat_with_tools(
        system_prompt="sys",
        messages=[
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "toolu_0", "name": "bash", "input": {}}],
            },
            {"role": "tool", "tool_call_id": "toolu_0", "content": '{"success": true}'},
        ],
        tools=[{"type": "function", "function": {"name": "bash"}}],
    )

    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].id == "toolu_1"
    assert result.tool_calls[0].name == "bash"
    sent_messages = messages_client.kwargs["messages"]
    assert sent_messages[1]["role"] == "user"
    assert sent_messages[1]["content"][0]["type"] == "tool_result"
    assert sent_messages[1]["content"][0]["tool_use_id"] == "toolu_0"


@pytest.mark.asyncio
async def test_anthropic_path_accepts_compacted_history_boundary():
    response = SimpleNamespace(content=[SimpleNamespace(type="text", text="done")])
    messages_client = DummyAnthropicMessagesClient(response=response)
    llm = DummyLLMAdapter(
        provider="anthropic",
        client=SimpleNamespace(messages=messages_client),
    )
    bridge = LLMProviderBridge(llm)
    bridge.is_anthropic = lambda: True

    await bridge.chat_with_tools(
        system_prompt="sys",
        messages=[
            {"role": "user", "content": "[context compacted] summary"},
            {"role": "assistant", "content": "continue"},
        ],
        tools=tool_catalog("lookup"),
    )

    assert messages_client.kwargs["messages"] == [
        {"role": "user", "content": "[context compacted] summary"},
        {"role": "assistant", "content": "continue"},
    ]


@pytest.mark.asyncio
async def test_anthropic_chat_response_converts_generic_image_blocks() -> None:
    text_block = SimpleNamespace(type="text", text="done")
    response = SimpleNamespace(
        content=[text_block], usage=SimpleNamespace(input_tokens=1, output_tokens=1)
    )
    messages_client = DummyAnthropicMessagesClient(response=response)
    llm = DummyLLMAdapter(
        provider="anthropic",
        client=SimpleNamespace(messages=messages_client),
    )
    bridge = LLMProviderBridge(llm)
    bridge.is_anthropic = lambda: True

    await bridge.chat_response(
        system_prompt="sys",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "describe this image"},
                    {"type": "image", "mime_type": "image/png", "data": "ZmFrZS1pbWFnZQ=="},
                ],
            }
        ],
    )

    sent_content = messages_client.kwargs["messages"][0]["content"]
    assert sent_content[0] == {"type": "text", "text": "describe this image"}
    assert sent_content[1]["type"] == "image"
    assert sent_content[1]["source"]["type"] == "base64"
    assert sent_content[1]["source"]["media_type"] == "image/png"
    assert sent_content[1]["source"]["data"] == "ZmFrZS1pbWFnZQ=="


@pytest.mark.asyncio
@pytest.mark.parametrize("thinking_depth", [ThinkingDepth.NONE, None, ThinkingDepth.MEDIUM])
async def test_glm_ordinary_chat_options_follow_thinking_request(thinking_depth):
    llm = DummyLLMAdapter(provider="glm")
    result = await LLMProviderBridge(llm).chat(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        thinking_depth=thinking_depth,
    )
    assert result == "chat-ok"
    assert llm.chat_kwargs["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "hi"},
    ]
    if thinking_depth is ThinkingDepth.NONE:
        assert llm.chat_kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
    else:
        assert "extra_body" not in llm.chat_kwargs


@pytest.mark.asyncio
async def test_glm_chat_with_tools_disables_thinking_for_openai_compatible_path():
    message = SimpleNamespace(content="ok", tool_calls=[])
    response = SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(provider="glm", client=client)
    bridge = LLMProviderBridge(llm)

    await bridge.chat_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        tools=tool_catalog("lookup"),
        thinking_depth=ThinkingDepth.NONE,
    )

    assert client.kwargs["extra_body"] == {"thinking": {"type": "disabled"}}


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["chat_response", "chat_with_tools"])
@pytest.mark.parametrize("priority", [None, LLMRequestPriority.LOW])
@pytest.mark.parametrize("origin", list(LLMRequestPriority))
async def test_public_entries_forward_request_options_through_shared_limiter(entry, priority, origin):
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(
                    content='{"summary":"ok"}', tool_calls=[], role="assistant"
                ),
                finish_reason="stop",
            )
        ]
    )
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(
        model="gpt-5.2",
        provider="openai",
        client=client,
        base_url="https://api.openai.com/v1",
        provider_instance_id="openai",
    )
    limiter = RecordingConcurrencyLimiter()
    bridge = LLMProviderBridge(llm, concurrency_limiter=limiter)
    options = (
        {"json_mode": True}
        if entry == "chat_response"
        else {
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "file_read",
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ]
        }
    )
    if priority is not None:
        options["priority"] = priority
    with model_priority_scope(origin), model_priority_scope(LLMRequestPriority.HIGH):
        result = await getattr(bridge, entry)(
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            timeout_seconds=180.0,
            **options
        )
    assert effective_model_priority() is LLMRequestPriority.HIGH
    assert result.content == '{"summary":"ok"}'
    assert client.kwargs["timeout"] == 180.0
    expected_prompt = "sys"
    if entry == "chat_response":
        expected_prompt += "\n\nReturn exactly one JSON object with no Markdown or surrounding text."
    assert client.kwargs["messages"] == [
        {"role": "system", "content": expected_prompt},
        {"role": "user", "content": "hi"},
    ]
    if entry == "chat_response":
        assert client.kwargs["response_format"] == {"type": "json_object"}
    else:
        assert client.kwargs["tools"] == options["tools"]
    assert limiter.calls == [
        {
            "key": "openai::openai::api::api.openai.com::gpt-5.2::chat",
            "limit": 4,
            "priority": origin if priority is None else priority,
        }
    ]


@pytest.mark.asyncio
async def test_chat_response_stream_uses_shared_concurrency_limiter() -> None:
    llm = DummyLLMAdapter(
        model="gpt-5.2",
        provider="openai",
        client=None,
        base_url="https://api.openai.com/v1",
        provider_instance_id="openai",
    )
    limiter = RecordingConcurrencyLimiter()
    bridge = LLMProviderBridge(llm, concurrency_limiter=limiter)

    with model_priority_scope(LLMRequestPriority.LOW):
        events = [
            event
            async for event in bridge.chat_response_stream(
                system_prompt="sys",
                messages=[{"role": "user", "content": "hi"}],
                priority=LLMRequestPriority.HIGH,
            )
        ]

    assert [event.kind for event in events] == ["text_delta", "done"]
    assert events[0].text == "chat-ok"
    assert limiter.calls[-1] == {
        "key": "openai::openai::api::api.openai.com::gpt-5.2::chat",
        "limit": 4,
        "priority": LLMRequestPriority.LOW,
    }


@pytest.mark.parametrize(
    ("endpoint", "defer_background"),
    [
        ("http://127.0.0.1:11434/v1", True),
        ("http://[::1]:8080/v1", True),
        ("LOCALHOST:1234/v1", True),
        ("http://192.168.1.23:8000/v1", False),
        ("https://api.openai.com/v1", False),
        (None, False),
    ],
)
def test_only_implicit_loopback_limits_defer_background(monkeypatch, endpoint, defer_background):
    config = _build_test_llm_config()
    monkeypatch.setattr("magi.llm.provider_bridge.options.get_config", lambda: config)
    bridge = LLMProviderBridge(DummyLLMAdapter(base_url=endpoint))
    key = bridge._operations._build_concurrency_key("chat")
    options = bridge._operations._chat_limiter_options(key)
    assert options["limit"] == 4
    assert options.get("defer_background", False) is defer_background

    for limit in (1, 4, 8):
        config.llm.model_runtime_overrides[key] = LLMConcurrencyOverrideSettings(max_concurrency=limit)
        assert bridge._operations._chat_limiter_options(key) == {"limit": limit}


@pytest.mark.asyncio
async def test_chat_response_prefers_shared_override_over_local_fallback(
    monkeypatch,
) -> None:
    message = SimpleNamespace(content="ok", tool_calls=[], role="assistant")
    response = SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(
        model="gpt-5.2",
        provider="openai",
        client=client,
        base_url="https://api.openai.com/v1",
        provider_instance_id="openai",
    )
    limiter = RecordingConcurrencyLimiter()
    bridge = LLMProviderBridge(llm, concurrency_limiter=limiter)

    override_config = _build_test_llm_config(override_limit=7)
    default_config = _build_test_llm_config()

    monkeypatch.setattr(
        "magi.llm.provider_bridge.options.get_config", lambda: override_config, raising=False
    )

    await bridge.chat_response(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert limiter.calls[-1]["limit"] == 7

    monkeypatch.setattr(
        "magi.llm.provider_bridge.options.get_config", lambda: default_config, raising=False
    )

    await bridge.chat_response(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert limiter.calls[-1]["limit"] == 4

    fallback_client = DummyOpenAIClient(response=response)
    fallback_llm = DummyLLMAdapter(
        model="test-model",
        provider="custom",
        client=fallback_client,
        base_url="https://gateway.example.com/v1",
    )
    fallback_bridge = LLMProviderBridge(fallback_llm, concurrency_limiter=limiter)

    monkeypatch.setattr(
        "magi.llm.provider_bridge.options.get_config",
        lambda: _build_test_llm_config(),
        raising=False,
    )

    await fallback_bridge.chat_response(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert limiter.calls[-1]["limit"] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "provider,model", [("openai", "gpt-5.2"), ("anthropic", "claude-sonnet-4-6")]
)
async def test_real_adapters_isolate_limiter_buckets_by_endpoint(provider, model, monkeypatch):
    from magi.llm import openai as openai_module, anthropic as anthropic_module
    from unittest.mock import Mock

    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="ok", tool_calls=[]), finish_reason="stop"
            )
        ],
        content=[SimpleNamespace(type="text", text="ok")],
    )
    client = (
        DummyOpenAIClient(response)
        if provider == "openai"
        else SimpleNamespace(messages=DummyAnthropicMessagesClient(response))
    )
    constructor = Mock(return_value=client)
    if provider == "openai":
        monkeypatch.setattr(openai_module, "AsyncOpenAI", constructor)
        monkeypatch.setattr(openai_module.httpx, "AsyncClient", Mock())
        adapter_type = OpenAIAdapter
    else:
        monkeypatch.setattr(anthropic_module, "AsyncAnthropic", constructor)
        monkeypatch.setattr(anthropic_module, "DefaultAsyncHttpxClient", Mock())
        adapter_type = AnthropicAdapter
    limiter = RecordingConcurrencyLimiter()
    for host in ["gateway.example.com", "other.example.com"]:
        adapter = adapter_type(api_key="sk-test", model=model, base_url=f"https://{host}/v1")
        result = await LLMProviderBridge(adapter, concurrency_limiter=limiter).chat_response(
            system_prompt="sys", messages=[{"role": "user", "content": "hi"}]
        )
        assert result.content == "ok"
        api_root = f"https://{host}/v1" if provider == "openai" else f"https://{host}"
        assert constructor.call_args.kwargs["base_url"] == api_root
    assert limiter.calls == [
        {
            "key": f"{provider}::{provider}::api::{host}::{model}::chat",
            "limit": 4,
            "priority": LLMRequestPriority.HIGH,
        }
        for host in ["gateway.example.com", "other.example.com"]
    ]


def test_anthropic_adapter_uses_sdk_owned_http_client(monkeypatch) -> None:
    from magi.llm import anthropic as anthropic_module

    sdk_http_client = object()
    captured: dict[str, Any] = {}

    def build_http_client(**kwargs):
        captured["http_client_options"] = kwargs
        return sdk_http_client

    def build_anthropic_client(**kwargs):
        captured["client_options"] = kwargs
        return SimpleNamespace(messages=SimpleNamespace())

    monkeypatch.setattr(
        anthropic_module,
        "DefaultAsyncHttpxClient",
        build_http_client,
    )
    monkeypatch.setattr(anthropic_module, "AsyncAnthropic", build_anthropic_client)

    AnthropicAdapter(
        api_key="sk-test",
        model="claude-sonnet-4-6",
        proxy_url="http://127.0.0.1:8080",
    )

    assert captured["http_client_options"] == {
        "proxy": "http://127.0.0.1:8080",
        "trust_env": False,
        "follow_redirects": False,
    }
    assert captured["client_options"]["http_client"] is sdk_http_client


@pytest.mark.asyncio
async def test_chat_response_exposes_openai_metadata_for_empty_content():
    message = SimpleNamespace(content="", tool_calls=[], role="assistant")
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=4, total_tokens=16),
    )
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(provider="glm", client=client)
    bridge = LLMProviderBridge(llm)

    result = await bridge.chat_response(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        thinking_depth=None,
    )

    assert result.content == ""
    assert result.metadata is not None
    assert result.metadata["finish_reason"] == "stop"
    assert result.metadata["has_content"] is False
    assert result.metadata["provider"] == "glm"
    assert "raw_message" not in result.metadata
    assert result.usage is not None
    assert result.usage.prompt_tokens == 12
    assert result.usage.completion_tokens == 4
    assert result.usage.total_tokens == 16


@pytest.mark.asyncio
async def test_chat_response_keeps_usage_out_of_metadata() -> None:
    message = SimpleNamespace(content="hello", tool_calls=[], role="assistant")
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=12, completion_tokens=4, total_tokens=16),
    )
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(model="gpt-5.6", provider="openai", client=client)
    bridge = LLMProviderBridge(llm)

    result = await bridge.chat_response(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        thinking_depth=None,
    )

    assert "trace_metrics" not in result.metadata
    assert result.usage is not None
    assert result.usage.prompt_tokens == 12
    assert result.usage.completion_tokens == 4
    assert result.usage.total_tokens == 16


@pytest.mark.asyncio
async def test_openai_content_cannot_grant_tool_authority() -> None:
    printed_content = (
        "<tool_call>agent"
        "<arg_key>timeout_seconds</arg_key><arg_value>30</arg_value>"
        "<arg_key>run_in_background</arg_key><arg_value>false</arg_value>"
        "<arg_key>description</arg_key><arg_value>analyze repo</arg_value>"
        "</tool_call>"
    )
    message = SimpleNamespace(content=printed_content, tool_calls=[])
    response = SimpleNamespace(choices=[SimpleNamespace(message=message)])
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(provider="openai", client=client)
    bridge = LLMProviderBridge(llm)

    result = await bridge.chat_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "run tools"}],
        tools=[{"type": "function", "function": {"name": "agent"}}],
    )

    assert result.tool_calls == []
    assert result.content == ""
    assert result.assistant_message is None
    assert not result.metadata.get("blank_chat_stop")


class TestAnthropicThinkingOptions:
    """Options-host behavior for the Anthropic extended-thinking path.

    These exercise ``_apply_provider_options`` directly: the bridge's
    ``is_anthropic`` override forces the ANTHROPIC_BUDGET dialect, then the
    host applies the budget/adaptive + sampling-param rules.
    """

    @staticmethod
    def _anthropic_host(model: str):
        llm = DummyLLMAdapter(model=model, provider="anthropic")
        bridge = LLMProviderBridge(llm)
        bridge.is_anthropic = lambda: True
        return bridge._operations

    def test_budgeted_model_strips_sampling_and_bumps_max_tokens(self) -> None:
        host = self._anthropic_host("claude-opus-4-6")
        # An explicit limit of 4096 is below the medium thinking budget (8192).
        kwargs = {
            "max_tokens": 4096,
            "temperature": 0.7,
            "top_k": 40,
            "top_p": 0.5,
            "model": "claude-opus-4-6",
        }
        result = host._apply_provider_options(kwargs, ThinkingDepth.MEDIUM)

        assert "temperature" not in result
        assert "top_k" not in result
        assert "top_p" not in result  # 0.5 outside [0.95, 1.0] → dropped
        assert result["thinking"] == {"type": "enabled", "budget_tokens": 8192}
        # budget (8192) >= max_tokens (4096) → bumped to budget + 4096.
        assert result["max_tokens"] == 8192 + 4096

    def test_budgeted_model_keeps_valid_top_p_and_sufficient_max_tokens(self) -> None:
        host = self._anthropic_host("claude-sonnet-4-6")
        kwargs = {
            "max_tokens": 20000,
            "temperature": 0.7,
            "top_p": 0.97,
        }
        result = host._apply_provider_options(kwargs, ThinkingDepth.LOW)

        assert "temperature" not in result
        assert result["top_p"] == 0.97  # within [0.95, 1.0] → kept
        assert result["thinking"] == {"type": "enabled", "budget_tokens": 2048}
        # max_tokens already exceeds budget → untouched.
        assert result["max_tokens"] == 20000

    @pytest.mark.parametrize(
        "model,depth", [("claude-opus-4-8", ThinkingDepth.HIGH), ("claude-fable-5", ThinkingDepth.MAX)]
    )
    def test_adaptive_models_use_no_budget(self, model, depth) -> None:
        host = self._anthropic_host(model)
        kwargs = {"max_tokens": 4096, "temperature": 0.7, "top_k": 40}
        result = host._apply_provider_options(kwargs, depth)

        assert result["thinking"] == {"type": "adaptive"}
        assert "budget_tokens" not in result["thinking"]
        assert "temperature" not in result
        assert "top_k" not in result
        # adaptive models do not get a max_tokens bump.
        assert result["max_tokens"] == 4096


    def test_none_leaves_temperature_and_adds_no_thinking(self) -> None:
        host = self._anthropic_host("claude-opus-4-6")
        kwargs = {"max_tokens": 4096, "temperature": 0.7, "top_p": 0.5}
        result = host._apply_provider_options(kwargs, ThinkingDepth.NONE)

        assert result["temperature"] == 0.7
        assert result["top_p"] == 0.5
        assert "thinking" not in result
        assert result["max_tokens"] == 4096


@pytest.mark.parametrize(
    "case_expected_thinking,case_thinking_depth",
    [
        pytest.param(False, ThinkingDepth.NONE, id="explicit_off"),
        pytest.param(True, None, id="default_depth"),
    ],
)
@pytest.mark.asyncio
async def test_dashscope_thinking_flag_follows_request(
    case_expected_thinking, case_thinking_depth
):
    llm = DummyLLMAdapter(provider="dashscope")
    bridge = LLMProviderBridge(llm)
    await bridge.chat(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        thinking_depth=case_thinking_depth,
    )
    assert llm.chat_kwargs["extra_body"] == {"enable_thinking": case_expected_thinking}


@pytest.mark.asyncio
async def test_dashscope_chat_with_tools_disables_thinking_for_openai_compatible_path():
    message = SimpleNamespace(content="ok", tool_calls=[])
    response = SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])
    client = DummyOpenAIClient(response=response)
    llm = DummyLLMAdapter(provider="dashscope", client=client)
    bridge = LLMProviderBridge(llm)

    await bridge.chat_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        tools=tool_catalog("lookup"),
        thinking_depth=ThinkingDepth.NONE,
    )

    assert client.kwargs["extra_body"] == {"enable_thinking": False}

@pytest.mark.parametrize("model", ["claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-1",
                                    "claude-sonnet-5-6", "claude-opus-5-6"])
@pytest.mark.parametrize("depth", list(ThinkingDepth))
def test_current_mandatory_thinking_models_preserve_effort(model, depth):
    host = TestAnthropicThinkingOptions._anthropic_host(model)
    if depth is ThinkingDepth.MINIMAL:
        with pytest.raises(ValueError, match="Unsupported exact reasoning depth"):
            host._apply_provider_options({"max_tokens": 4096}, depth)
        return
    result = host._apply_provider_options(
        {"max_tokens": 4096, "temperature": 0.7, "top_p": 0.99, "top_k": 5}, depth
    )
    assert result["thinking"] == {"type": "adaptive"}
    assert result["output_config"]["effort"] == ("low" if depth is ThinkingDepth.NONE else depth.value)
    assert not {"temperature", "top_p", "top_k"} & result.keys()
    assert result["max_tokens"] == (16_384 if depth is ThinkingDepth.NONE else 4_096)


def test_current_optional_thinking_model_explicitly_disables_thinking():
    host = TestAnthropicThinkingOptions._anthropic_host("claude-haiku-5-5")
    result = host._apply_provider_options({"temperature": 0.7}, ThinkingDepth.NONE)
    assert result["thinking"] == {"type": "disabled"}
    assert "temperature" not in result


@pytest.mark.parametrize("model", ["glm-5.4", "glm-5.3", "glm-5.3-flash", "glm-5.3-flashx"])
@pytest.mark.parametrize("depth,effort", [(ThinkingDepth.NONE, "low"), (ThinkingDepth.MEDIUM, "high"), (ThinkingDepth.MAX, "max")])
def test_current_glm_models_always_think(model, depth, effort):
    bridge = LLMProviderBridge(DummyLLMAdapter(model=model, provider="glm"))
    result = bridge._operations._apply_provider_options({}, depth)
    assert result["extra_body"]["thinking"] == {"type": "enabled", "clear_thinking": False}
    assert result["reasoning_effort"] == effort
    assert bridge.resolve_effective_reasoning_depth(depth).value == effort


@pytest.mark.asyncio
@pytest.mark.parametrize("parts", [("part 1", " part 2"), ("",)])
async def test_tool_roundtrip_preserves_provider_reasoning(parts):
    message = SimpleNamespace(content="", reasoning_content="".join(parts), encrypted_content="opaque", tool_calls=[
        SimpleNamespace(id="call_1", function=SimpleNamespace(name="lookup", arguments='{"key":"value"}'))
    ])
    response = SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="tool_calls")])
    bridge = LLMProviderBridge(DummyLLMAdapter(provider="glm", client=DummyOpenAIClient(response=response)))
    result = await bridge.chat_with_tools(
        "sys", [{"role": "user", "content": "hi"}], [{"type": "function", "function": {"name": "lookup"}}],
    )
    assert result.assistant_message["reasoning_content"] == "".join(parts)
    assert result.assistant_message["encrypted_content"] == "opaque"
    from magi.llm.provider_bridge.tool_streaming import _OpenAIToolStreamState
    state = _OpenAIToolStreamState()
    for part in parts:
        await bridge._operations._emit_openai_reasoning_delta(SimpleNamespace(reasoning_content=part), state)
    await bridge._operations._handle_openai_tool_stream_chunk(
        SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(encrypted_content="whole-frame"))]), state
    )
    state.tool_calls_by_index[0] = {"id": "call_1", "name": "lookup", "arguments_parts": ['{}']}
    state.has_tool_calls = True
    streamed = await bridge._operations._build_openai_tool_stream_result(bridge._operations, state)
    assert streamed.provider_response.assistant_message["reasoning_content"] == "".join(parts)
    assert streamed.provider_response.assistant_message["encrypted_content"] == "whole-frame"

@pytest.mark.asyncio
@pytest.mark.parametrize("provider,model", [
    ("kimi", "kimi-k3.1-pro"), ("kimi", "kimi-k3.2-flash"), ("minimax", "MiniMax-M3.1-Flash"),
    ("minimax", "MiniMax-M4"), ("minimax", "MiniMax-M4-Highspeed"),
])
@pytest.mark.parametrize("depth,expected", [(ThinkingDepth.NONE, "low"), (ThinkingDepth.LOW, "low"), (ThinkingDepth.MAX, "max")])
async def test_new_always_on_models_use_effort_without_sampling(provider, model, depth, expected):
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="hello", tool_calls=[]), finish_reason="stop")])
    client = DummyOpenAIClient(response=response)
    bridge = LLMProviderBridge(DummyLLMAdapter(model=model, provider=provider, client=client))
    await bridge.chat_response("sys", [{"role": "user", "content": "hi"}], thinking_depth=depth)
    assert client.kwargs["reasoning_effort"] == expected
    assert "temperature" not in client.kwargs
    assert "thinking" not in client.kwargs.get("extra_body", {})
    assert bridge.resolve_effective_reasoning_depth(depth).value == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("generate", [False, True])
async def test_direct_anthropic_calls_skip_thinking_blocks(streaming, generate):
    calls = []
    class Stream:
        closed = False
        async def __aiter__(self):
            yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="thinking_delta", thinking="private"))
            yield SimpleNamespace(type="content_block_delta", delta=SimpleNamespace(type="text_delta", text="answer"))
        async def close(self):
            self.closed = True
    stream = Stream()
    async def create(**kwargs):
        calls.append(kwargs)
        return stream if streaming else SimpleNamespace(content=[SimpleNamespace(type="thinking", thinking="private"), SimpleNamespace(type="text", text="answer")])
    adapter = AnthropicAdapter.__new__(AnthropicAdapter)
    adapter._model = "claude-sonnet-5-5"
    adapter._client = SimpleNamespace(messages=SimpleNamespace(create=create))
    method = getattr(adapter, ("generate" if generate else "chat") + ("_stream" if streaming else ""))
    arg = "hello" if generate else [{"role": "user", "content": "hello"}]
    if streaming:
        assert "".join([part async for part in method(arg, top_p=0.97)]) == "answer"
        assert stream.closed
    else:
        assert await method(arg, top_p=0.97) == "answer"
    assert "temperature" not in calls[0] and "top_p" not in calls[0]

@pytest.mark.asyncio
@pytest.mark.parametrize("depth,disabled", [(ThinkingDepth.NONE, True), (ThinkingDepth.HIGH, False)])
async def test_current_mimo_uses_supported_thinking_and_output_limit(depth, disabled):
    client = DummyOpenAIClient(response=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="hello", tool_calls=[]), finish_reason="stop")]))
    bridge = LLMProviderBridge(DummyLLMAdapter(model="mimo-v2.6-pro", provider="xiaomimimo", client=client))
    await bridge.chat_response("sys", [{"role": "user", "content": "hi"}], max_tokens=1234, thinking_depth=depth)
    assert client.kwargs["max_completion_tokens"] == 1234
    assert "max_tokens" not in client.kwargs
    assert (client.kwargs.get("extra_body", {}).get("thinking", {}).get("type") == "disabled") is disabled
    assert ("temperature" in client.kwargs) is disabled
    assert bridge.resolve_effective_reasoning_depth(depth) == depth


@pytest.mark.parametrize("model,provider,depth,effort", [
    ("gemini-4-neon", "gemini", ThinkingDepth.MAX, "xhigh"),
    ("gemini-helium", "gemini", ThinkingDepth.MAX, "xhigh"),
    ("gemini-helium", "gemini", ThinkingDepth.NONE, "minimal"),
    ("gemini-4-carbon", "gemini", ThinkingDepth.MAX, "high"),
    ("grok-4.3", "grok", ThinkingDepth.NONE, "none"),
    ("grok-4.3", "grok", ThinkingDepth.MAX, "medium"),
    ("grok-4.7", "grok", ThinkingDepth.MAX, "xhigh"),
    ("kimi-k3.1-pro", "kimi", ThinkingDepth.MEDIUM, "high"),
    ("kimi-k3.2-flash", "kimi", ThinkingDepth.MEDIUM, "medium"),
    ("qwen4-35b-a3b", "dashscope", ThinkingDepth.MEDIUM, "high"),
    ("qwen3.8-flash", "dashscope", ThinkingDepth.MEDIUM, "medium"),
    ("qwen3.8-flash", "dashscope", ThinkingDepth.HIGH, "xhigh"),
    ("gemini-4-hydrogen", "gemini", ThinkingDepth.NONE, "low"),
    ("gemini-3.5-flash-lite", "gemini", ThinkingDepth.NONE, "minimal"),
    ("gemini-3.6-flash", "gemini", ThinkingDepth.NONE, "minimal"),
    ("gemini-3.7-flash", "gemini", ThinkingDepth.NONE, "low"),
    ("gemini-3.8-flash", "gemini", ThinkingDepth.NONE, "low"),
    ("qwen4-max", "dashscope", ThinkingDepth.MEDIUM, "high"),
    ("qwen4-max", "dashscope", ThinkingDepth.MAX, "xhigh"),
    ("qwen4-max", "dashscope", ThinkingDepth.NONE, None),
])
def test_model_specific_reasoning_options(model, provider, depth, effort):
    bridge = LLMProviderBridge(DummyLLMAdapter(model=model, provider=provider))
    options = bridge._operations._apply_provider_options({"max_tokens": 32}, depth)
    assert options.get("reasoning_effort") == effort
    if provider == "dashscope":
        assert options["extra_body"]["enable_thinking"] is (effort is not None)
    elif depth is ThinkingDepth.NONE:
        assert options["max_tokens"] == (32 if effort == "none" else 16_384)
    projected = {"minimal": "low", "xhigh": "max", None: "none"}.get(effort, effort)
    assert bridge.resolve_effective_reasoning_depth(depth).value == projected


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False])
async def test_tool_signature_survives_followup_request(stream):
    from magi.llm.provider_bridge.tool_streaming import _OpenAIToolStreamState

    extra = {"google": {"thought_signature": "signed-call"}}
    calls = [SimpleNamespace(index=i, id=f"call_{i}", function=SimpleNamespace(name="lookup", arguments="{}"))
             for i in range(2)]
    bridge = LLMProviderBridge(DummyLLMAdapter(provider="gemini"))
    ops = bridge._operations
    if stream:
        state = _OpenAIToolStreamState()
        await ops._handle_openai_tool_call_deltas(calls, state)
        await ops._handle_openai_tool_call_deltas([
            SimpleNamespace(index=1, id=None, function=None, extra_content=extra)
        ], state)
        result = (await ops._build_openai_tool_stream_result(ops, state)).provider_response
    else:
        calls[1].extra_content = extra
        result = ops._parse_openai_response(SimpleNamespace(choices=[SimpleNamespace(
            finish_reason="tool_calls", message=SimpleNamespace(content=None, tool_calls=calls)
        )]), allow_calls=True)
    outbound = ops._convert_messages_to_openai([result.assistant_message])[0]["tool_calls"]
    assert "extra_content" not in outbound[0]
    assert outbound[1]["extra_content"] == extra


@pytest.mark.asyncio
@pytest.mark.parametrize(("call_id", "name", "arguments"), [
    ("a", "tool", "{}"), ("", "tool", "{}"), ("b", " ", "{}"), ("b", "tool", ""),
    ("b", "tool", '{"x":'), ("b", "tool", '{"x":1,"x":2}'), ("b", "tool", '[]'),
    ("b", "tool", '{"size":NaN}'),
])
async def test_malformed_tool_batch_does_not_publish_any_completed_call(monkeypatch, call_id, name, arguments):
    from magi.llm.provider_bridge.tool_protocol import UnexpectedToolCallError
    from magi.llm.provider_bridge.tool_streaming import _OpenAIToolStreamState

    emitted = []

    async def record(event):
        emitted.append(event)

    monkeypatch.setattr("magi.llm.provider_bridge.tool_streaming.emit_stream_event", record)
    bridge = LLMProviderBridge(DummyLLMAdapter(provider="openai"))
    state = _OpenAIToolStreamState()
    calls = []
    for index, (identifier, tool_name, raw) in enumerate([("a", "ask_user_question", "{}"), (call_id, name, arguments)]):
        calls.append(SimpleNamespace(id=identifier, function=SimpleNamespace(name=tool_name, arguments=raw)))
        state.tool_calls_by_index[index] = {"id": identifier, "name": tool_name, "arguments_parts": [raw]}
    state.has_tool_calls = True
    state.usage_data = SimpleNamespace(prompt_tokens=12, completion_tokens=4, total_tokens=16)
    response = SimpleNamespace(usage=state.usage_data, choices=[
        SimpleNamespace(message=SimpleNamespace(content="", tool_calls=calls), finish_reason="tool_calls"),
    ])
    with pytest.raises(UnexpectedToolCallError) as plain:
        bridge._operations._parse_openai_response(response, allow_calls=True)
    with pytest.raises(UnexpectedToolCallError) as streamed:
        await bridge._operations._build_openai_tool_stream_result(bridge._operations, state)
    assert plain.value.usage == streamed.value.usage
    assert plain.value.usage.total_tokens == 16
    assert not any(event.kind == "tool_call_end" for event in emitted)


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["chat", "chat_response", "chat_response_stream", "chat_with_tools", "chat_with_tools_stream"])
@pytest.mark.parametrize("invalid", [True, False, "none", "deep", 0])
async def test_invalid_depth_never_opens_a_provider_request(entry, invalid):
    llm = DummyLLMAdapter(provider="glm")
    bridge = LLMProviderBridge(llm)
    kwargs = {"system_prompt": "sys", "messages": [], "thinking_depth": invalid}
    if "tools" in entry:
        kwargs["tools"] = []
    with pytest.raises(TypeError, match="ThinkingDepth"):
        result = getattr(bridge, entry)(**kwargs)
        if entry == "chat_response_stream":
            await anext(result)
        else:
            await result
    assert not llm.chat_kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["chat", "chat_response", "chat_with_tools"])
async def test_model_options_cannot_shift_into_a_different_positional_argument(entry):
    llm = DummyLLMAdapter(provider="glm")
    args = ["sys", []]
    if entry == "chat_with_tools":
        args.append([])
    with pytest.raises(TypeError):
        await getattr(LLMProviderBridge(llm), entry)(*args, 2048, 0.1, True)
    assert not llm.chat_kwargs


@pytest.mark.parametrize("model,provider,vendor,depth,expected", [
    ("gemini-helium", "custom", "generic", ThinkingDepth.MAX, {}),
    ("MiniMax-M4", "custom", "generic", ThinkingDepth.NONE, {}),
    ("glm-5.4", "dashscope", "glm", ThinkingDepth.NONE, {"reasoning_effort": "low"}),
    ("deepseek-v4.1-flash", "dashscope", "deepseek", ThinkingDepth.NONE,
     {"extra_body": {"enable_thinking": False}}),
    ("deepseek-v4.1-flash", "dashscope", "deepseek", ThinkingDepth.LOW,
     {"extra_body": {"enable_thinking": True}, "reasoning_effort": "low"}),
    ("DeepSeek-Flash", "minimax", "deepseek", ThinkingDepth.MEDIUM,
     {"extra_body": {"thinking": {"type": "enabled"}}, "reasoning_effort": "medium"}),
])
def test_hosted_reasoning_respects_endpoint_and_explicit_vendor(model, provider, vendor, depth, expected):
    from magi.config.models import ModelVendor

    adapter = DummyLLMAdapter(model=model, provider=provider)
    adapter._model_vendor_override = ModelVendor(vendor)
    bridge = LLMProviderBridge(adapter)
    assert bridge._operations._apply_provider_options({}, depth) == expected
    assert bridge.resolve_effective_reasoning_depth(depth).value == expected.get("reasoning_effort", "none")


@pytest.mark.parametrize("window,limit,expected", [
    (None, None, 16_384), (128_000, 2_048, 2_048), (16_384, None, 4_096),
])
def test_mandatory_thinking_floor_respects_capacity_and_context(window, limit, expected):
    from magi.llm.model_context import ModelContextProfile

    adapter = DummyLLMAdapter(model="grok-4.7", provider="grok")
    adapter.model_context = ModelContextProfile("grok", "grok-4.7", window, limit)
    result = LLMProviderBridge(adapter)._operations._apply_provider_options({"max_tokens": 32}, ThinkingDepth.NONE)
    assert result["max_tokens"] == expected
