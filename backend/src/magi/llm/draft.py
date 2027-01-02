"""Helpers for resolving temporary LLM draft settings."""

from __future__ import annotations

from typing import Callable

from ..config import get_config
from ..config.models import LLMProvider, LLMProviderSettings, LLMScenario, LLMSettings
from .connection import bind_model_settings, resolve_base_url, transport_for
from .factory import create_llm_adapter

AdapterFactory = Callable[..., object]


def build_adapter_from_provider(
    provider: LLMProviderSettings,
    *,
    model: str,
    provider_id: str | None = None,
    timeout: int = 60,
    scenario: LLMScenario = LLMScenario.CORE,
    adapter_factory: AdapterFactory = create_llm_adapter,
    proxy_url: str | None = None,
) -> object:
    """Build a temporary adapter from provider settings."""
    if not provider.enabled:
        raise ValueError("LLM provider must be enabled before use")
    chat_service = provider.services.chat
    if not chat_service.enabled:
        raise ValueError("LLM provider chat service must be enabled before use")
    runtime_provider_type = transport_for(provider)
    api_key = (chat_service.api_key or provider.api_key or "").strip()
    base_url = resolve_base_url(provider, scenario)
    if not api_key and runtime_provider_type != LLMProvider.CUSTOM.value:
        raise ValueError("LLM provider API key is required")
    if not (model or "").strip():
        raise ValueError("LLM model is required")

    if proxy_url is None:
        config = get_config()
        proxy_url = config.network.proxy_url() if hasattr(config, "network") else None

    adapter_kwargs = {
        "provider_type": runtime_provider_type,
        "api_key": api_key,
        "model": model.strip(),
        "base_url": base_url,
        "timeout": timeout,
        "proxy_url": proxy_url,
    }
    if provider.provider_plan:
        adapter_kwargs["provider_plan"] = provider.provider_plan
    adapter = adapter_factory(**adapter_kwargs)
    bind_model_settings(adapter, provider, provider_id, model.strip())
    return adapter


def resolve_adapter_for_scenario(
    scenario: LLMScenario,
    *,
    llm_settings: LLMSettings | None = None,
    adapter_factory: AdapterFactory = create_llm_adapter,
) -> object:
    """Resolve an adapter from draft settings or persisted config."""
    effective_settings = llm_settings or get_config().llm
    selection = effective_settings.selections.get(scenario.value)
    if selection is None:
        raise ValueError(f"Missing LLM selection for scenario '{scenario.value}'")
    if not selection.provider_id:
        raise ValueError(f"LLM scenario '{scenario.value}' is missing a provider")

    provider = effective_settings.providers.get(selection.provider_id)
    if provider is None:
        raise ValueError(
            f"LLM scenario '{scenario.value}' references unknown provider '{selection.provider_id}'"
        )

    return build_adapter_from_provider(
        provider,
        model=selection.model,
        provider_id=selection.provider_id,
        timeout=effective_settings.timeout,
        scenario=scenario,
        adapter_factory=adapter_factory,
    )
