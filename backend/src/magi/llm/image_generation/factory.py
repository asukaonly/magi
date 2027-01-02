"""Factory for provider-native image generation adapters."""

from __future__ import annotations

from urllib.parse import urlsplit

from magi_plugin_sdk.image_generation import ImageGenerationCapability, ImageGenInvalidParameterError

from ...config.llm_registry_model_resolution import resolve_provider_model_catalog
from ...config.llm_registry_plans import require_provider_plan
from ...config.llm_registry_models import (
    LLMImageGenerationModelMetaModel,
    LLMResolvedImageGenerationModelMetaModel,
    LLMProviderRegistryModel,
)
from ...config.models import LLMProviderSettings, LLMScenario, effective_service_api_key
from ..connection import resolve_base_url
from .base import ImageGenerationAdapter
from .registry import (
    get_image_generation_factory,
    is_registered_image_generation_protocol,
    registered_image_generation_protocols,
)


_ImageModel = LLMImageGenerationModelMetaModel | LLMResolvedImageGenerationModelMetaModel


def _image_meta_from_settings(
    *,
    provider_id: str,
    provider_settings: LLMProviderSettings,
    model: str,
    registry: LLMProviderRegistryModel,
) -> _ImageModel | None:
    if plan_id := provider_settings.provider_plan:
        try:
            require_provider_plan(
                registry, provider_settings.provider_type.value, plan_id, LLMScenario.IMAGE_GENERATION
            )
        except ValueError:
            return None

    resolved_catalog = resolve_provider_model_catalog(registry, provider_id, provider_settings)
    lowered_model = str(model or "").strip().lower()
    return next(
        (
            item
            for item in resolved_catalog.image_generation_models
            if item.id.lower() == lowered_model
        ),
        None,
    )


def _capability_from_meta(meta: _ImageModel) -> ImageGenerationCapability:
    return ImageGenerationCapability(
        supported_sizes=list(meta.supported_sizes),
        supported_qualities=list(meta.supported_qualities),
        supports_seed=bool(meta.supports_seed),
        supports_negative_prompt=bool(meta.supports_negative_prompt),
        supports_reference=bool(meta.supports_reference),
        max_n=int(meta.max_n or 1),
    )


def _native_protocol(provider_settings: LLMProviderSettings, meta: _ImageModel) -> str | None:
    image_generation = provider_settings.services.image_generation
    if image_generation.native_protocol:
        return str(image_generation.native_protocol).strip().lower()
    if meta.native_protocol and meta.native_protocol != "custom":
        return str(meta.native_protocol).strip().lower()
    return None


def is_image_generation_supported(
    *,
    provider_id: str,
    provider_settings: LLMProviderSettings,
    model: str,
    registry: LLMProviderRegistryModel,
) -> bool:
    """Return whether a provider/model can be routed to an implemented image adapter."""
    if not provider_settings.enabled or not provider_settings.services.image_generation.enabled:
        return False
    meta = _image_meta_from_settings(
        provider_id=provider_id,
        provider_settings=provider_settings,
        model=model,
        registry=registry,
    )
    if meta is None:
        return False
    protocol = _native_protocol(provider_settings, meta)
    if not protocol or not is_registered_image_generation_protocol(protocol):
        return False
    try:
        resolve_base_url(provider_settings, LLMScenario.IMAGE_GENERATION, registry=registry)
    except ValueError:
        return False
    return True


def create_image_generation_adapter(
    *,
    provider_id: str,
    provider_settings: LLMProviderSettings,
    model: str,
    registry: LLMProviderRegistryModel,
    timeout: int,
    proxy_url: str | None = None,
) -> ImageGenerationAdapter:
    """Create an image generation adapter from provider settings and registry metadata."""
    image_generation = provider_settings.services.image_generation
    if not provider_settings.enabled or not image_generation.enabled:
        raise ImageGenInvalidParameterError(
            f"Provider '{provider_id}' does not have image generation enabled.",
            field="image_generation.enabled",
            provider_id=provider_id,
        )
    api_key = effective_service_api_key(provider_settings, image_generation)
    if not api_key:
        raise ImageGenInvalidParameterError(
            f"Provider '{provider_id}' is missing an API key.",
            field="api_key",
            provider_id=provider_id,
        )

    meta = _image_meta_from_settings(
        provider_id=provider_id,
        provider_settings=provider_settings,
        model=model,
        registry=registry,
    )
    if meta is None:
        raise ImageGenInvalidParameterError(
            f"Model '{model}' is not configured as an image generation model for provider '{provider_id}'.",
            field="model",
            provider_id=provider_id,
        )

    protocol = _native_protocol(provider_settings, meta)
    factory = get_image_generation_factory(protocol or "")
    if factory is None:
        raise ImageGenInvalidParameterError(
            f"Image generation protocol '{protocol or 'unknown'}' is not supported yet.",
            field="native_protocol",
            allowed_values=registered_image_generation_protocols(),
            provider_id=provider_id,
        )

    try:
        base_url = resolve_base_url(provider_settings, LLMScenario.IMAGE_GENERATION, registry=registry)
    except ValueError as exc:
        raise ImageGenInvalidParameterError(str(exc), field="base_url", provider_id=provider_id) from exc
    effective_timeout = int(image_generation.timeout or timeout)
    adapter = factory(
        provider_id=provider_id,
        api_key=api_key,
        model=model,
        base_url=base_url,
        timeout=effective_timeout,
        proxy_url=proxy_url,
        capability=_capability_from_meta(meta),
    )
    override = provider_settings.model_metadata_overrides.get(model)
    actual_url = getattr(adapter, "_base_url", None) or getattr(getattr(adapter, "_client", None), "base_url", None) or base_url
    adapter.billing_context = {
        "provider": provider_settings.provider_type.value,
        "provider_plan": provider_settings.provider_plan,
        "endpoint_host": urlsplit(str(actual_url or "")).hostname,
        "cost_override": override.cost.model_dump(mode="json") if override and override.cost else None,
    }
    return adapter


__all__ = [
    "create_image_generation_adapter",
    "is_image_generation_supported",
]
