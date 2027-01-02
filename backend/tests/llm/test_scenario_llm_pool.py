from __future__ import annotations

import pytest

from magi.config.models import AppConfig, LLMProvider


def _custom_provider(base_provider, *, display_name: str, base_url: str, api_key: str, models: list[str]):
    provider = base_provider.model_copy(deep=True)
    provider.provider_type = LLMProvider.CUSTOM
    provider.display_name = display_name
    provider.services.chat.base_url = base_url
    provider.services.chat.api_key = api_key
    provider.api_format = "openai"
    provider.custom_models = list(models)
    provider.custom_default_model = models[0]
    return provider


class DummyAdapter:
    def __init__(self, *, provider_name: str, model_name: str) -> None:
        self._provider_name = provider_name
        self._model_name = model_name

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name


def _build_test_config() -> AppConfig:
    return AppConfig(
        llm={
            "providers": {
                "openai": {
                    "enabled": True,
                    "provider_type": LLMProvider.OPENAI,
                    "display_name": "OpenAI",
                    "services": {
                        "chat": {
                            "api_key": "sk-openai",
                            "base_url": "https://api.openai.com/v1",
                        },
                        "embedding": {
                            "api_key": "sk-openai",
                            "base_url": "https://api.openai.com/v1",
                        },
                    },
                },
                "anthropic": {
                    "enabled": True,
                    "provider_type": LLMProvider.ANTHROPIC,
                    "display_name": "Anthropic",
                    "services": {
                        "chat": {
                            "api_key": "sk-anthropic",
                            "base_url": "https://api.anthropic.com/v1",
                        },
                    },
                },
            },
            "selections": {
                "auxiliary": {
                    "provider_id": "openai",
                    "model": "gpt-5-mini",
                },
                "core": {
                    "provider_id": "anthropic",
                    "model": "claude-sonnet-4-6",
                },
                "embedding": {
                    "provider_id": "openai",
                    "model": "text-embedding-3-small",
                    "embedding_dimension": 512,
                },
            },
        }
    )


def _add_dashscope_coding_plan(config: AppConfig, plan_id: str = "codeplan") -> None:
    provider = config.llm.providers["openai"].model_copy(deep=True)
    provider.provider_type = LLMProvider.DASHSCOPE
    provider.display_name = "Alibaba Cloud Coding Plan"
    provider.provider_plan = plan_id
    provider.services.chat.api_key = "sk-sp-dashscope"
    provider.services.chat.base_url = "https://coding.dashscope.aliyuncs.com/v1"
    config.llm.providers["dashscope"] = provider
    config.llm.selections["core"].provider_id = "dashscope"
    config.llm.selections["core"].model = "qwen3.7-plus"
    config.llm.selections["auxiliary"].provider_id = "dashscope"
    config.llm.selections["auxiliary"].model = "qwen3.6-plus"


def test_scenario_llm_pool_returns_distinct_adapters_for_distinct_scenarios():
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    created: list[tuple[str, str]] = []

    def adapter_factory(
        *,
        provider_type: str,
        api_key: str,
        model: str,
        base_url: str | None,
        timeout: int,
        embedding_dimension: int | None = None,
        proxy_url: str | None = None,
    ) -> DummyAdapter:
        assert embedding_dimension is None
        created.append((provider_type, model))
        return DummyAdapter(provider_name=provider_type, model_name=model)

    pool = ScenarioLLMPool(config=_build_test_config(), adapter_factory=adapter_factory)

    context_llm = pool.get(LLMScenario.AUXILIARY)
    core_llm = pool.get(LLMScenario.CORE)

    assert context_llm.model_name == "gpt-5-mini"
    assert core_llm.model_name == "claude-sonnet-4-6"
    assert created == [("openai", "gpt-5-mini"), ("anthropic", "claude-sonnet-4-6")]


def test_scenario_llm_pool_projects_configured_tool_schema_limits():
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    selection = config.llm.selections["core"]
    selection.capability_override_enabled = True
    selection.limits.max_tool_schemas = 12
    selection.limits.max_schema_tokens = 4096

    def adapter_factory(**kwargs) -> DummyAdapter:  # type: ignore[no-untyped-def]
        return DummyAdapter(
            provider_name=str(kwargs["provider_type"]),
            model_name=str(kwargs["model"]),
        )

    resolved = ScenarioLLMPool(
        config=config,
        adapter_factory=adapter_factory,
    ).resolve(LLMScenario.CORE)

    assert resolved.context.max_tool_schemas == 12
    assert resolved.context.max_schema_tokens == 4096


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario_name", ["memory_summarizer", "timeline_diary_narrative"])
async def test_optional_scenario_resolves_usable_core_adapter(scenario_name, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool
    from magi.llm.factory import create_llm_adapter

    config = _build_test_config()
    config.llm.selections["core"].provider_id = "openai"
    config.llm.selections["core"].model = "gpt-5-mini"
    config.llm.selections.pop(scenario_name, None)
    scenario = LLMScenario(scenario_name)
    pool = ScenarioLLMPool(config=config, adapter_factory=create_llm_adapter)
    resolved = pool.resolve(scenario)
    adapter = resolved.adapter
    assert (resolved.context.provider_id, resolved.context.model_id) == ("openai", "gpt-5-mini")
    assert pool.get(scenario) is adapter
    request = AsyncMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="fallback response"))]
        )
    )
    monkeypatch.setattr(adapter._client.chat.completions, "create", request)
    try:
        assert (
            await adapter.chat([{"role": "user", "content": "summarize this"}])
            == "fallback response"
        )
        request.assert_awaited_once()
        assert request.await_args.kwargs["model"] == "gpt-5-mini"
        assert request.await_args.kwargs["messages"] == [
            {"role": "user", "content": "summarize this"}
        ]
    finally:
        await adapter._client.close()


def test_scenario_llm_pool_allows_interactive_scenarios_for_coding_plan() -> None:
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    _add_dashscope_coding_plan(config)
    created: list[dict[str, object]] = []

    def adapter_factory(**kwargs) -> DummyAdapter:  # type: ignore[no-untyped-def]
        created.append(dict(kwargs))
        return DummyAdapter(provider_name=str(kwargs["provider_type"]), model_name=str(kwargs["model"]))

    pool = ScenarioLLMPool(config=config, adapter_factory=adapter_factory)

    assert pool.get(LLMScenario.CORE).model_name == "qwen3.7-plus"
    assert pool.get(LLMScenario.AUXILIARY).model_name == "qwen3.6-plus"
    assert [item["provider_plan"] for item in created] == ["codeplan", "codeplan"]


def test_scenario_llm_pool_rejects_background_scenario_for_coding_plan() -> None:
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    _add_dashscope_coding_plan(config)
    pool = ScenarioLLMPool(
        config=config,
        adapter_factory=lambda **kwargs: DummyAdapter(
            provider_name=str(kwargs["provider_type"]),
            model_name=str(kwargs["model"]),
        ),
    )

    try:
        pool.get(LLMScenario.MEMORY_SUMMARIZER)
    except ValueError as exc:
        assert "does not allow scenario 'memory_summarizer'" in str(exc)
    else:
        raise AssertionError("Expected ScenarioLLMPool to reject background plan usage")


def test_scenario_llm_pool_rejects_unknown_provider_plan() -> None:
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    _add_dashscope_coding_plan(config, plan_id="unknown-plan")
    pool = ScenarioLLMPool(
        config=config,
        adapter_factory=lambda **kwargs: DummyAdapter(
            provider_name=str(kwargs["provider_type"]),
            model_name=str(kwargs["model"]),
        ),
    )

    try:
        pool.get(LLMScenario.CORE)
    except ValueError as exc:
        assert "Unknown LLM provider plan 'unknown-plan'" in str(exc)
    else:
        raise AssertionError("Expected ScenarioLLMPool to reject an unknown plan")


def test_scenario_llm_pool_resolves_adapter_and_context_profile_together():
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    selection = config.llm.selections["core"]
    selection.limits.context_window = 1_000_000
    selection.limits.max_output_tokens = 64_000

    pool = ScenarioLLMPool(
        config=config,
        adapter_factory=lambda **kwargs: DummyAdapter(
            provider_name=str(kwargs["provider_type"]),
            model_name=str(kwargs["model"]),
        ),
    )

    resolved = pool.resolve(LLMScenario.CORE)

    assert resolved.adapter.model_name == "claude-sonnet-4-6"
    assert resolved.context.provider_id == "anthropic"
    assert resolved.context.model_id == "claude-sonnet-4-6"
    assert resolved.context.context_window == 1_000_000
    assert resolved.context.max_output_tokens == 64_000


def test_scenario_llm_pool_rejects_disabled_provider_reference():
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    config.llm.providers["anthropic"].enabled = False

    pool = ScenarioLLMPool(
        config=config,
        adapter_factory=lambda **kwargs: DummyAdapter(
            provider_name=str(kwargs["provider_type"]),
            model_name=str(kwargs["model"]),
        ),
    )

    try:
        pool.get(LLMScenario.CORE)
    except ValueError as exc:
        assert "disabled provider" in str(exc)
    else:
        raise AssertionError("Expected ScenarioLLMPool to reject disabled provider references")


def test_scenario_llm_pool_refresh_rebuilds_cached_adapter():
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    created: list[str] = []

    def adapter_factory(
        *,
        provider_type: str,
        api_key: str,
        model: str,
        base_url: str | None,
        timeout: int,
        embedding_dimension: int | None = None,
        proxy_url: str | None = None,
    ) -> DummyAdapter:
        assert embedding_dimension is None
        created.append(model)
        return DummyAdapter(provider_name=provider_type, model_name=model)

    config = _build_test_config()
    pool = ScenarioLLMPool(config=config, adapter_factory=adapter_factory)

    first = pool.get(LLMScenario.CORE)

    updated = _build_test_config()
    updated.llm.selections["core"].model = "claude-opus-4-6"
    pool.refresh(updated)
    second = pool.get(LLMScenario.CORE)

    assert first is not second
    assert second.model_name == "claude-opus-4-6"
    assert created == ["claude-sonnet-4-6", "claude-opus-4-6"]


def test_scenario_llm_pool_passes_embedding_dimension_for_embedding_scenario():
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    created: list[dict[str, object]] = []

    def adapter_factory(**kwargs) -> DummyAdapter:  # type: ignore[no-untyped-def]
        created.append(dict(kwargs))
        return DummyAdapter(provider_name=str(kwargs["provider_type"]), model_name=str(kwargs["model"]))

    pool = ScenarioLLMPool(config=_build_test_config(), adapter_factory=adapter_factory)

    embedding_llm = pool.get(LLMScenario.EMBEDDING)

    assert embedding_llm.model_name == "text-embedding-3-small"
    assert created == [
        {
            "provider_type": "openai",
            "api_key": "sk-openai",
            "model": "text-embedding-3-small",
            "base_url": "https://api.openai.com/v1",
            "timeout": 60,
            "embedding_dimension": 512,
            "proxy_url": None,
        }
    ]


@pytest.mark.parametrize(
    "display_name,base_url,api_key,model",
    [
        pytest.param(
            "My Gateway",
            "https://llm.example.com/v1",
            "sk-custom",
            "gpt-4.1-mini",
            id="authenticated-gateway",
        ),
        pytest.param(
            "Local Gateway", "http://127.0.0.1:11434/v1", "", "local-model", id="keyless-local"
        ),
    ],
)
def test_scenario_llm_pool_maps_custom_provider_to_runtime_api_format(
    display_name, base_url, api_key, model
):
    """Custom OpenAI-compatible providers route through the OpenAI adapter,
    keeping ``custom`` as the adapter-level provider name. Vendor (and
    therefore reasoning dialect) is resolved later from
    ``ModelVendor`` declared on the resolved model meta — not from URL
    or display name during adapter construction."""
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    created: list[dict[str, object]] = []
    config = _build_test_config()
    config.llm.providers["custom_openai"] = _custom_provider(
        config.llm.providers["openai"],
        display_name=display_name,
        base_url=base_url,
        api_key=api_key,
        models=[model],
    )
    config.llm.selections["core"].provider_id = "custom_openai"
    config.llm.selections["core"].model = model

    def adapter_factory(**kwargs) -> DummyAdapter:  # type: ignore[no-untyped-def]
        created.append(dict(kwargs))
        return DummyAdapter(provider_name=str(kwargs["provider_type"]), model_name=str(kwargs["model"]))

    pool = ScenarioLLMPool(config=config, adapter_factory=adapter_factory)

    core_llm = pool.get(LLMScenario.CORE)

    assert core_llm.provider_name == "custom"
    assert created == [
        {
            "provider_type": "custom",
            "api_key": api_key,
            "model": model,
            "base_url": base_url,
            "timeout": 60,
            "embedding_dimension": None,
            "proxy_url": None,
        }
    ]


@pytest.mark.parametrize(
    "provider_id_value,model_value,display_name_value,endpoint,api_key_value",
    [
        pytest.param(
            "custom_glm",
            "glm-5",
            "Zai",
            "https://open.bigmodel.cn/api/coding/paas/v4",
            "sk-custom-glm",
            id="scenario_llm_pool_keeps_custom_label_for_glm_compatible_gateway",
        ),
        pytest.param(
            "custom_dashscope",
            "qwen-plus",
            "Bailian",
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "sk-custom-dashscope",
            id="scenario_llm_pool_keeps_custom_label_for_dashscope_gateway",
        ),
    ],
)
def test_scenario_llm_pool_preserves_custom_gateway_identity(
    provider_id_value, model_value, display_name_value, endpoint, api_key_value
) -> None:
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    created: list[dict[str, object]] = []
    config = _build_test_config()
    config.llm.providers[provider_id_value] = _custom_provider(
        config.llm.providers["openai"],
        display_name=display_name_value,
        base_url=endpoint,
        api_key=api_key_value,
        models=[model_value],
    )
    config.llm.selections["core"].provider_id = provider_id_value
    config.llm.selections["core"].model = model_value

    def adapter_factory(**kwargs) -> DummyAdapter:
        created.append(dict(kwargs))
        return DummyAdapter(
            provider_name=str(kwargs["provider_type"]), model_name=str(kwargs["model"])
        )

    pool = ScenarioLLMPool(config=config, adapter_factory=adapter_factory)
    core_llm = pool.get(LLMScenario.CORE)
    assert core_llm.provider_name == "custom"
    assert created == [
        {
            "provider_type": "custom",
            "api_key": api_key_value,
            "model": model_value,
            "base_url": endpoint,
            "timeout": 60,
            "embedding_dimension": None,
            "proxy_url": None,
        }
    ]


@pytest.mark.asyncio
async def test_custom_gateway_keeps_identity_and_resolves_model_dialect(monkeypatch):
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool
    from magi.llm.factory import create_llm_adapter
    from magi.llm.provider_bridge import LLMProviderBridge
    import magi.llm.provider_bridge.options as options
    from magi.config.models import ModelVendor
    from magi.llm.reasoning_dialect import ReasoningDialect

    config = _build_test_config()
    config.llm.providers["custom_dashscope_glm"] = _custom_provider(
        config.llm.providers["openai"],
        display_name="Bailian",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key="fixture-key",
        models=["glm-4"],
    )
    config.llm.selections["core"].provider_id = "custom_dashscope_glm"
    config.llm.selections["core"].model = "glm-4"
    monkeypatch.setattr(options, "get_config", lambda: config)
    adapter = ScenarioLLMPool(config=config, adapter_factory=create_llm_adapter).get(
        LLMScenario.CORE
    )
    try:
        assert adapter.provider_name == "custom"
        assert adapter.model_name == "glm-4"
        assert adapter.base_url.rstrip("/") == "https://dashscope.aliyuncs.com/compatible-mode/v1"
        bridge = LLMProviderBridge(adapter)
        assert bridge._operations._resolve_model_vendor() == ModelVendor.GLM
        assert bridge._operations._resolve_reasoning_dialect() == ReasoningDialect.GLM_TOGGLE
    finally:
        await adapter._client.close()


@pytest.mark.asyncio
async def test_interactive_plan_adapter_cannot_be_reused_by_unattended_jobs():
    from magi.llm.background_budget import unattended_model_scope
    from magi.llm.provider_bridge import LLMProviderBridge, ModelDispatchRejected

    adapter = DummyAdapter(provider_name="glm", model_name="glm-5.3")
    adapter.provider_plan = "codeplan"
    bridge = LLMProviderBridge(adapter)
    with pytest.raises(ModelDispatchRejected, match="background work"):
        await bridge.chat_response("", [], event_context={"request_kind": "memory:l2_extraction"})
    with unattended_model_scope("scheduled"), pytest.raises(ModelDispatchRejected, match="background work"):
        await anext(bridge.chat_response_stream("", [], event_context={"request_kind": "chat:turn"}))


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["anthropic/claude-sonnet-5-5", "claude-sonnet-4-6", "private-alias"])
async def test_gateway_uses_account_vendor_without_crossing_sdk_protocols(monkeypatch, model):
    import httpx
    import json
    from magi.config.models import LLMModelMetadataOverrideSettings, ModelVendor
    from magi.llm.draft import resolve_adapter_for_scenario
    from magi.llm.factory import create_llm_adapter
    from magi.llm.provider_bridge import LLMProviderBridge
    from magi.llm.scenario_pool import LLMScenario, ScenarioLLMPool

    config = _build_test_config()
    provider = _custom_provider(
        config.llm.providers["openai"], display_name="Proxy", base_url="https://relay.test/v1",
        api_key="test", models=[model],
    )
    config.llm.providers["custom_123"] = provider
    config.llm.selections["core"].provider_id = "custom_123"
    config.llm.selections["core"].model = model
    if model == "private-alias":
        provider.model_metadata_overrides[model] = LLMModelMetadataOverrideSettings(vendor=ModelVendor.DEEPSEEK)
    monkeypatch.setattr("magi.llm.provider_bridge.options.get_config", lambda: config)
    requests = []

    async def respond(_transport, request):
        assert request.url.path == "/v1/chat/completions"
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "chatcmpl-test", "object": "chat.completion", "created": 1, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        })

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    runtime = ScenarioLLMPool(config=config, adapter_factory=create_llm_adapter).get(LLMScenario.CORE)
    draft = config.llm.model_copy(deep=True)
    draft.providers["custom_123"].model_metadata_overrides.clear()
    preview = resolve_adapter_for_scenario(LLMScenario.CORE, llm_settings=draft)
    for adapter in (runtime, preview):
        try:
            assert adapter.provider_instance_id == "custom_123"
            response = await LLMProviderBridge(adapter).chat_response(
                "System", [{"role": "user", "content": "hello"}], cache_system=True
            )
            assert response.content == "ok"
        finally:
            await adapter._client.close()
    for index, payload in enumerate(requests):
        assert payload["model"] == model
        assert "output_config" not in payload
        assert "cache_control" not in str(payload)
        if model == "private-alias" and index == 0:
            assert payload["thinking"] == {"type": "enabled"}
        else:
            assert "thinking" not in payload


def test_draft_embedding_uses_its_own_service_even_when_chat_is_disabled():
    from magi.config.models import LLMScenario, LLMSelectionSettings
    from magi.llm.draft import resolve_adapter_for_scenario

    settings = _build_test_config().llm
    provider = settings.providers["openai"]
    provider.services.chat.enabled = False
    provider.services.chat.api_key = "chat-only"
    provider.services.embedding.enabled = True
    provider.services.embedding.base_url = "https://vector.invalid/v1"
    provider.services.embedding.api_key = "embedding-only"
    settings.selections["embedding"] = LLMSelectionSettings(
        provider_id="openai", model="my-embedding", embedding_dimension=768,
    )
    sent = {}

    def build(**kwargs):
        sent.update(kwargs)
        return DummyAdapter(provider_name=kwargs["provider_type"], model_name=kwargs["model"])

    adapter = resolve_adapter_for_scenario(LLMScenario.EMBEDDING, llm_settings=settings, adapter_factory=build)
    assert adapter.model_name == "my-embedding"
    assert sent["embedding_dimension"] == 768
    assert sent["base_url"] == "https://vector.invalid/v1" and sent["api_key"] == "embedding-only"
    provider.services.embedding.enabled = False
    with pytest.raises(ValueError, match="embedding service"):
        resolve_adapter_for_scenario(LLMScenario.EMBEDDING, llm_settings=settings, adapter_factory=build)


def test_transports_require_an_explicit_model():
    from magi.llm.anthropic import AnthropicAdapter
    from magi.llm.openai import OpenAIAdapter

    for adapter in (OpenAIAdapter, AnthropicAdapter):
        with pytest.raises(TypeError, match="model"):
            adapter(api_key="test")
        with pytest.raises(ValueError, match="model"):
            adapter(api_key="test", model=" ")


def test_whitespace_service_key_inherits_the_same_account_for_runtime_and_draft():
    from magi.config.models import LLMScenario, LLMSelectionSettings
    from magi.llm.draft import resolve_adapter_for_scenario
    from magi.llm.scenario_pool import ScenarioLLMPool

    config = _build_test_config()
    provider = config.llm.providers["openai"]
    provider.api_key = "  fixture-shared  "
    provider.services.chat.api_key = "   "
    config.llm.selections["core"] = LLMSelectionSettings(provider_id="openai", model="gpt-6-luna")
    keys = []

    def build(**kwargs):
        keys.append(kwargs["api_key"])
        return DummyAdapter(provider_name=kwargs["provider_type"], model_name=kwargs["model"])

    ScenarioLLMPool(config=config, adapter_factory=build).get(LLMScenario.CORE)
    resolve_adapter_for_scenario(LLMScenario.CORE, llm_settings=config.llm, adapter_factory=build)
    assert keys == ["fixture-shared", "fixture-shared"]
