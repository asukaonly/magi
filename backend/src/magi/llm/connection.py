"""Resolve a model connection before choosing an SDK or sending credentials."""

from __future__ import annotations

from .base import LLMAdapter
from ..config.loader import get_llm_provider_registry_file
from ..config.llm_registry import (
    LLMProviderRegistryModel,
    find_provider_meta,
    require_provider_plan,
    load_llm_provider_registry,
)
from ..config.models import LLMProvider, LLMProviderSettings, LLMScenario, effective_service_base_url


def provider_registry() -> LLMProviderRegistryModel:
    return load_llm_provider_registry(
        get_llm_provider_registry_file(), fallback=LLMProviderRegistryModel()
    )


def transport_for(provider: LLMProviderSettings) -> str:
    """Keep the provider identity separate from the transport of a custom gateway."""
    if provider.provider_type != LLMProvider.CUSTOM:
        return str(provider.provider_type.value)
    api_format = (provider.api_format or "openai").strip().lower()
    if api_format == "openai":
        return LLMProvider.CUSTOM.value
    if api_format == "anthropic":
        return LLMProvider.ANTHROPIC.value
    raise ValueError(f"Unsupported custom provider api_format: {provider.api_format}")


def resolve_base_url(
    provider: LLMProviderSettings,
    scenario: LLMScenario,
    *,
    registry: LLMProviderRegistryModel | None = None,
) -> str:
    """Require the selected provider's endpoint, even when its SDK has a default."""
    service = {
        LLMScenario.EMBEDDING: provider.services.embedding,
        LLMScenario.IMAGE_GENERATION: provider.services.image_generation,
    }.get(scenario, provider.services.chat)
    explicit = effective_service_base_url(provider, service)
    provider_type = provider.provider_type.value
    registry = registry or provider_registry()
    plan_id = (provider.provider_plan or "").strip()
    if plan_id:
        default = require_provider_plan(registry, provider_type, plan_id, scenario).default_base_url
    else:
        meta = find_provider_meta(registry, provider_type)
        default = meta.default_base_url if meta else None
    address = explicit or (default or "").strip()
    if not address:
        raise ValueError(f"LLM provider '{provider_type}' is missing a base URL for scenario '{scenario.value}'")
    return address


def resolve_adapter_base_url(
    provider_type: str,
    provider_plan: str | None,
    base_url: str | None,
    *,
    scenario: LLMScenario = LLMScenario.CORE,
) -> str:
    """Resolve bare native clients without trusting SDK environment defaults."""
    explicit = (base_url or "").strip()
    if explicit:
        return explicit
    provider = LLMProviderSettings(provider_type=LLMProvider(provider_type), provider_plan=provider_plan)
    return resolve_base_url(provider, scenario)


def bind_model_settings(
    adapter: LLMAdapter,
    provider: LLMProviderSettings,
    provider_id: str | None,
    model: str,
) -> None:
    """Bind the selected account's override, including the absence of a draft override."""
    adapter._provider_instance_id = provider_id
    override = provider.model_metadata_overrides.get(model)
    adapter._model_vendor_override = override.vendor if override else None
