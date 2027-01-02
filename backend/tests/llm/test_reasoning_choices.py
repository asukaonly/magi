"""Exact effort choices must match the active model's real parameter mapping."""

from __future__ import annotations

import pytest

from magi.config.models import AppConfig, LLMProviderSettings, LLMScenario, LLMSelectionSettings, ThinkingDepth
from magi.core.reasoning import FixedReasoning, ReasoningEffort
from magi.llm.connection import provider_registry
from magi.llm.factory import create_llm_adapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.llm.reasoning_choices import core_reasoning_options
from magi.llm.scenario_pool import ScenarioLLMPool


def _config(provider: str, model: str, plan: str | None = None) -> AppConfig:
    config = AppConfig()
    config.llm.providers["account"] = LLMProviderSettings(
        provider_type=provider, provider_plan=plan, api_key="dummy"
    )
    config.llm.selections["core"] = LLMSelectionSettings(provider_id="account", model=model)
    return config


@pytest.mark.parametrize(("provider", "model", "plan", "levels"), [
    ("openai", "gpt-6.2-sol", None, "low medium high xhigh max"),
    ("openai", "gpt-6-luna", None, "off low medium high xhigh max"),
    ("openai", "gpt-5.4", None, "off low medium high xhigh"),
    ("openai", "gpt-5.2-2025-12-11", None, "off low medium high xhigh"),
    ("anthropic", "claude-opus-5-6", None, "low medium high xhigh max"),
    ("anthropic", "claude-haiku-5-5", None, "off low medium high xhigh max"),
    ("gemini", "gemini-4-neon", None, "low medium high xhigh"),
    ("gemini", "gemini-4-carbon", None, "low medium high"),
    ("gemini", "gemini-helium", None, "minimal low medium high xhigh"),
    ("gemini", "gemini-3.8-flash", None, "low medium high"),
    ("grok", "grok-4.3", None, "off low medium"),
    ("glm", "glm-5.4", "codeplan", "low high max"),
    ("deepseek", "deepseek-flash", None, "off low high max"),
    ("minimax", "DeepSeek-Flash", "tokenplan", "off low medium high xhigh max"),
    ("minimax", "MiniMax-M4", None, "low medium high xhigh max"),
    ("kimi", "kimi-k3.2-flash", None, "low medium high xhigh max"),
    ("dashscope", "qwen4-35b-a3b", "tokenplan", "off low high xhigh"),
    ("dashscope", "qwen3.8-flash", None, "off low medium xhigh"),
    ("dashscope", "qwen3.7-plus", "codeplan", "off on"),
    ("xiaomimimo", "mimo-v2.6-pro", "tokenplan", "off on"),
])
@pytest.mark.asyncio
async def test_choices_match_bound_request(provider, model, plan, levels):
    config = _config(provider, model, plan)
    choices = core_reasoning_options(config, provider_registry())
    assert choices and [level.value for level in choices.efforts] == levels.split()
    pool = ScenarioLLMPool(config=config, adapter_factory=create_llm_adapter)
    adapter = pool.get(LLMScenario.CORE)
    bridge = LLMProviderBridge(adapter)
    try:
        assert bridge.reasoning_options() == choices
        for level in choices.efforts:
            choice = FixedReasoning(model_key=choices.model_key, effort=level)
            assert choices.accepts(choice)
            depth = ThinkingDepth({"off": "none", "on": "high"}.get(level.value, level.value))
            request = bridge._operations._apply_provider_options({}, depth)
            body = {**request, **request.get("extra_body", {})}
            thinking = body.get("thinking", {}).get("type")
            if level is ReasoningEffort.OFF:
                assert (thinking == "disabled" or body.get("enable_thinking") is False
                        or body.get("reasoning_effort") == "none")
            elif level is ReasoningEffort.ON:
                assert thinking == "enabled" or body.get("enable_thinking") is True
            else:
                assert body.get("reasoning_effort", body.get("output_config", {}).get("effort")) == level.value
                assert thinking != "disabled"
        if "xhigh" not in levels:
            with pytest.raises(ValueError, match="Unsupported exact reasoning depth"):
                bridge._operations._apply_provider_options({}, ThinkingDepth.XHIGH)
    finally:
        await adapter._client.close()


def test_unverified_and_disabled_choices_are_hidden():
    registry = provider_registry()
    config = _config("custom", "private-model")
    account = config.llm.providers["account"]
    account.base_url = "https://test.invalid/v1"
    assert core_reasoning_options(config, registry) is None
    selection = config.llm.selections["core"]
    selection.model = "claude-sonnet-5-6"
    assert core_reasoning_options(config, registry) is None
    account.api_format = "anthropic"
    assert core_reasoning_options(config, registry)
    selection.capability_override_enabled = True
    selection.capabilities.reasoning = False
    assert core_reasoning_options(config, registry) is None
    selection.capabilities.reasoning = True
    account.services.chat.enabled = False
    assert core_reasoning_options(config, registry) is None


@pytest.mark.parametrize(("provider", "model"), [
    ("openai", "gpt-6.3-astra-unknown"),
    ("anthropic", "claude-opus-5-new"),
    ("gemini", "gemini-4-unknown"),
    ("glm", "glm-5.4-local"),
    ("kimi", "kimi-k3.2-new"),
    ("custom", "gemini-4-unknown"),
])
def test_family_name_is_insufficient_to_offer_fixed_levels(provider, model):
    config = _config(provider, model)
    config.llm.providers["account"].base_url = "https://test.invalid/v1"
    assert core_reasoning_options(config, provider_registry()) is None


def test_options_change_with_connection_but_do_not_depend_on_secrets():
    config = _config("glm", "glm-5.4")
    registry = provider_registry()
    account = config.llm.providers["account"]
    options = core_reasoning_options(config, registry)
    assert options
    account.api_key = "another-key"
    assert core_reasoning_options(config, registry) == options
    account.services.chat.base_url = "https://test.invalid/v1"
    custom = core_reasoning_options(config, registry)
    account.provider_plan = "codeplan"
    plan = core_reasoning_options(config, registry)
    config.llm.providers["second"] = account
    config.llm.selections["core"].provider_id = "second"
    second = core_reasoning_options(config, registry)
    assert custom and plan and second
    assert len({options.model_key, custom.model_key, plan.model_key, second.model_key}) == 4
    assert "test.invalid" not in second.model_dump_json()
