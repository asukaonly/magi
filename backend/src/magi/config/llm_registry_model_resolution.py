"""Model metadata resolution for the LLM provider registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional

from .models import (
    LLMCapabilitiesSettings,
    LLMCapabilityOverridesSettings,
    LLMLimitsOverrideSettings,
    LLMLimitsSettings,
    LLMModelCostModel,
    LLMModelMetadataOverrideSettings,
    LLMProviderSettings,
    LLMScenario,
    ModelVendor,
)
from .vendor_detection import detect_vendor_from_hints
from .llm_registry_models import (
    LLMEmbeddingModelMetaModel,
    LLMImageGenerationModelMetaModel,
    LLMModelMetaModel,
    LLMProviderMetaModel,
    LLMProviderPlanModel,
    LLMProviderRegistryModel,
    LLMResolvedEmbeddingModelMetaModel,
    LLMResolvedImageGenerationModelMetaModel,
    LLMResolvedModelMetaModel,
    LLMResolvedProviderCatalogModel,
)


def _apply_capability_overrides(
    base: LLMCapabilitiesSettings,
    overrides: Optional[LLMCapabilityOverridesSettings],
) -> LLMCapabilitiesSettings:
    if overrides is None:
        return base.model_copy(deep=True)

    payload = base.model_dump()
    for key, value in overrides.model_dump(exclude_none=True).items():
        payload[key] = value
    return LLMCapabilitiesSettings.model_validate(payload)


def _apply_limit_overrides(
    base: LLMLimitsSettings,
    overrides: Optional[LLMLimitsOverrideSettings],
) -> LLMLimitsSettings:
    if overrides is None:
        return base.model_copy(deep=True)

    payload = base.model_dump()
    for key, value in overrides.model_dump(exclude_none=True).items():
        payload[key] = value
    return LLMLimitsSettings.model_validate(payload)


def _default_chat_modalities(
    capabilities: LLMCapabilitiesSettings,
) -> tuple[list[str], list[str]]:
    input_modalities = ["text"]
    if capabilities.vision:
        input_modalities.append("image")

    output_modalities = ["text"]
    if capabilities.image_output:
        output_modalities.append("image")
    if capabilities.embedding:
        output_modalities.append("embedding")
    return input_modalities, output_modalities


def _default_embedding_modalities(
    capabilities: LLMCapabilitiesSettings,
) -> tuple[list[str], list[str]]:
    input_modalities = ["text"]
    if capabilities.vision:
        input_modalities.append("image")

    output_modalities = ["embedding"]
    if capabilities.image_output:
        output_modalities.append("image")
    return input_modalities, output_modalities


def _default_image_generation_modalities(
    capabilities: LLMCapabilitiesSettings,
) -> tuple[list[str], list[str]]:
    input_modalities = ["text"]
    if capabilities.vision:
        input_modalities.append("image")
    return input_modalities, ["image"]


def _resolve_chat_model(
    *,
    model_id: str,
    source: str,
    label: Optional[str],
    capabilities: LLMCapabilitiesSettings,
    limits: LLMLimitsSettings,
    cost: Optional[LLMModelCostModel],
    provider_options_example: Dict[str, Any],
    override: Optional[LLMModelMetadataOverrideSettings],
    base_vendor: Optional[ModelVendor] = None,
) -> LLMResolvedModelMetaModel:
    resolved_capabilities = _apply_capability_overrides(
        capabilities,
        override.capabilities if override is not None else None,
    )
    resolved_limits = _apply_limit_overrides(
        limits,
        override.limits if override is not None else None,
    )
    input_modalities, output_modalities = _default_chat_modalities(resolved_capabilities)
    # vendor priority: user override > registry-declared base > GENERIC
    if override is not None and override.vendor is not None:
        resolved_vendor = override.vendor
    elif base_vendor is not None:
        resolved_vendor = base_vendor
    else:
        resolved_vendor = ModelVendor.GENERIC
    return LLMResolvedModelMetaModel(
        id=model_id,
        label=(override.label if override is not None and override.label else label or model_id),
        description=override.description if override is not None else None,
        icon=override.icon if override is not None else None,
        source=source,
        hidden=(
            bool(override.hidden) if override is not None and override.hidden is not None else False
        ),
        preferred=(
            bool(override.preferred)
            if override is not None and override.preferred is not None
            else False
        ),
        vendor=resolved_vendor,
        capabilities=resolved_capabilities,
        limits=resolved_limits,
        cost=(
            override.cost.model_copy(deep=True)
            if override is not None and override.cost is not None
            else cost.model_copy(deep=True) if cost is not None else None
        ),
        input_modalities=(
            list(override.input_modalities)
            if override is not None and override.input_modalities is not None
            else input_modalities
        ),
        output_modalities=(
            list(override.output_modalities)
            if override is not None and override.output_modalities is not None
            else output_modalities
        ),
        provider_options_example=(
            dict(override.provider_options_example)
            if override is not None and override.provider_options_example is not None
            else dict(provider_options_example)
        ),
    )


def _resolve_embedding_model(
    *,
    model_id: str,
    source: str,
    label: Optional[str],
    dimensions: list[int],
    capabilities: LLMCapabilitiesSettings,
    limits: LLMLimitsSettings,
    cost: Optional[LLMModelCostModel],
    provider_options_example: Dict[str, Any],
    override: Optional[LLMModelMetadataOverrideSettings],
) -> LLMResolvedEmbeddingModelMetaModel:
    resolved_capabilities = _apply_capability_overrides(
        capabilities,
        override.capabilities if override is not None else None,
    )
    resolved_limits = _apply_limit_overrides(
        limits,
        override.limits if override is not None else None,
    )
    input_modalities, output_modalities = _default_embedding_modalities(resolved_capabilities)
    resolved_dimensions = (
        list(override.dimensions)
        if override is not None and override.dimensions is not None
        else list(dimensions)
    )
    return LLMResolvedEmbeddingModelMetaModel(
        id=model_id,
        label=(override.label if override is not None and override.label else label or model_id),
        description=override.description if override is not None else None,
        icon=override.icon if override is not None else None,
        source=source,
        hidden=(
            bool(override.hidden) if override is not None and override.hidden is not None else False
        ),
        preferred=(
            bool(override.preferred)
            if override is not None and override.preferred is not None
            else False
        ),
        capabilities=resolved_capabilities,
        dimensions=resolved_dimensions,
        limits=resolved_limits,
        cost=(
            override.cost.model_copy(deep=True)
            if override is not None and override.cost is not None
            else cost.model_copy(deep=True) if cost is not None else None
        ),
        input_modalities=(
            list(override.input_modalities)
            if override is not None and override.input_modalities is not None
            else input_modalities
        ),
        output_modalities=(
            list(override.output_modalities)
            if override is not None and override.output_modalities is not None
            else output_modalities
        ),
        provider_options_example=(
            dict(override.provider_options_example)
            if override is not None and override.provider_options_example is not None
            else dict(provider_options_example)
        ),
    )


def _resolve_image_generation_model(
    *,
    model_id: str,
    source: str,
    label: Optional[str],
    capabilities: LLMCapabilitiesSettings,
    limits: LLMLimitsSettings,
    cost: Optional[LLMModelCostModel],
    provider_options_example: Dict[str, Any],
    override: Optional[LLMModelMetadataOverrideSettings],
    supported_sizes: Optional[list[str]] = None,
    supported_qualities: Optional[list[str]] = None,
    supports_seed: bool = False,
    supports_negative_prompt: bool = False,
    supports_reference: bool = False,
    max_n: int = 1,
    native_protocol: str = "custom",
) -> LLMResolvedImageGenerationModelMetaModel:
    resolved_capabilities = _image_generation_capabilities(capabilities, override)
    resolved_limits = _apply_limit_overrides(
        limits,
        override.limits if override is not None else None,
    )
    return LLMResolvedImageGenerationModelMetaModel(
        **_image_generation_base_payload(
            model_id=model_id,
            source=source,
            label=label,
            capabilities=resolved_capabilities,
            limits=resolved_limits,
            cost=cost,
            provider_options_example=provider_options_example,
            override=override,
        ),
        supported_sizes=list(supported_sizes or []),
        supported_qualities=list(supported_qualities or []),
        supports_seed=bool(supports_seed),
        supports_negative_prompt=bool(supports_negative_prompt),
        supports_reference=bool(supports_reference),
        max_n=max(1, int(max_n or 1)),
        native_protocol=str(native_protocol or "custom"),
    )


def _image_generation_capabilities(
    capabilities: LLMCapabilitiesSettings,
    override: Optional[LLMModelMetadataOverrideSettings],
) -> LLMCapabilitiesSettings:
    resolved_capabilities = _apply_capability_overrides(
        capabilities,
        override.capabilities if override is not None else None,
    )
    resolved_capabilities.image_output = True
    resolved_capabilities.embedding = False
    return resolved_capabilities


def _image_generation_base_payload(
    *,
    model_id: str,
    source: str,
    label: Optional[str],
    capabilities: LLMCapabilitiesSettings,
    limits: LLMLimitsSettings,
    cost: Optional[LLMModelCostModel],
    provider_options_example: Dict[str, Any],
    override: Optional[LLMModelMetadataOverrideSettings],
) -> dict[str, Any]:
    input_modalities, output_modalities = _default_image_generation_modalities(
        capabilities
    )
    return {
        "id": model_id,
        "label": (override.label if override is not None and override.label else label or model_id),
        "description": override.description if override is not None else None,
        "icon": override.icon if override is not None else None,
        "source": source,
        "hidden": (
            bool(override.hidden) if override is not None and override.hidden is not None else False
        ),
        "preferred": (
            bool(override.preferred)
            if override is not None and override.preferred is not None
            else False
        ),
        "capabilities": capabilities,
        "limits": limits,
        "cost": (
            override.cost.model_copy(deep=True)
            if override is not None and override.cost is not None
            else cost.model_copy(deep=True) if cost is not None else None
        ),
        **_image_generation_io_payload(
            input_modalities=input_modalities,
            output_modalities=output_modalities,
            provider_options_example=provider_options_example,
            override=override,
        ),
    }


def _image_generation_io_payload(
    *,
    input_modalities: list[str],
    output_modalities: list[str],
    provider_options_example: Dict[str, Any],
    override: Optional[LLMModelMetadataOverrideSettings],
) -> dict[str, Any]:
    return {
        "input_modalities": (
            list(override.input_modalities)
            if override is not None and override.input_modalities is not None
            else input_modalities
        ),
        "output_modalities": (
            list(override.output_modalities)
            if override is not None and override.output_modalities is not None
            else output_modalities
        ),
        "provider_options_example": (
            dict(override.provider_options_example)
            if override is not None and override.provider_options_example is not None
            else dict(provider_options_example)
        ),
    }


def find_provider_meta(
    registry: LLMProviderRegistryModel,
    provider_id: str,
) -> Optional[LLMProviderMetaModel]:
    lowered = str(provider_id or "").strip().lower()
    for provider in registry.providers:
        if provider.id.lower() == lowered:
            return provider
    return None


def find_provider_plan(
    provider: LLMProviderMetaModel,
    plan_id: str | None,
) -> Optional[LLMProviderPlanModel]:
    lowered = str(plan_id or "").strip().lower()
    if not lowered:
        return None
    for plan in provider.plans:
        if plan.id.lower() == lowered:
            return plan
    return None


def require_provider_plan(
    registry: LLMProviderRegistryModel,
    provider_type: str,
    plan_id: str,
    scenario: LLMScenario | None = None,
) -> LLMProviderPlanModel:
    """Reject unknown plans and unsupported uses before saving or dispatching."""
    meta = find_provider_meta(registry, provider_type)
    plan = find_provider_plan(meta, plan_id) if meta else None
    if plan is None:
        raise ValueError(f"Unknown LLM provider plan '{plan_id}' for provider '{provider_type}'")
    if scenario is not None and plan.allowed_scenarios is not None and scenario not in plan.allowed_scenarios:
        raise ValueError(f"LLM provider plan '{plan_id}' does not allow scenario '{scenario.value}'")
    return plan


def resolve_provider_plan_meta(
    provider: LLMProviderMetaModel,
    plan_id: str | None,
) -> LLMProviderMetaModel:
    """Return provider metadata after applying a selected provider plan."""

    plan = find_provider_plan(provider, plan_id)
    if plan is None:
        return provider

    effective = provider.model_copy(deep=True)
    if plan.default_model is not None:
        effective.default_model = plan.default_model
    if plan.default_classify_model is not None:
        effective.default_classify_model = plan.default_classify_model
    if plan.default_base_url is not None:
        effective.default_base_url = plan.default_base_url
    if plan.chat_models is not None:
        effective.chat_models = [model.model_copy(deep=True) for model in plan.chat_models]
    if plan.embedding_models is not None:
        effective.embedding_models = [
            model.model_copy(deep=True) for model in plan.embedding_models
        ]
    if plan.image_generation_models is not None:
        effective.image_generation_models = [
            model.model_copy(deep=True) for model in plan.image_generation_models
        ]
    if plan.audio_generation_models is not None:
        effective.audio_generation_models = [
            model.model_copy(deep=True) for model in plan.audio_generation_models
        ]
    if plan.fields is not None:
        effective.fields = {**effective.fields, **plan.fields}
    effective.resolved_chat_models = []
    effective.resolved_embedding_models = []
    effective.resolved_image_generation_models = []
    return effective


def _provider_plan_value(provider_settings: Optional[LLMProviderSettings]) -> str | None:
    return (
        str(getattr(provider_settings, "provider_plan", "") or "").strip().lower()
        if provider_settings is not None
        else None
    ) or None


def find_chat_model_meta(
    registry: LLMProviderRegistryModel,
    provider_id: str,
    model_id: str,
    provider_plan: str | None = None,
) -> Optional[LLMModelMetaModel]:
    provider_meta = find_provider_meta(registry, provider_id)
    if provider_meta is None:
        return None

    provider = resolve_provider_plan_meta(provider_meta, provider_plan)
    lowered_model = str(model_id or "").strip().lower()
    for model in provider.chat_models:
        if model.id.lower() == lowered_model:
            return model
    return None


def find_embedding_model_meta(
    registry: LLMProviderRegistryModel,
    provider_id: str,
    model_id: str,
    provider_plan: str | None = None,
) -> Optional[LLMEmbeddingModelMetaModel]:
    provider_meta = find_provider_meta(registry, provider_id)
    if provider_meta is None:
        return None

    provider = resolve_provider_plan_meta(provider_meta, provider_plan)
    lowered_model = str(model_id or "").strip().lower()
    for model in provider.embedding_models:
        if model.id.lower() == lowered_model:
            return model
    return None


def find_image_generation_model_meta(
    registry: LLMProviderRegistryModel,
    provider_id: str,
    model_id: str,
    provider_plan: str | None = None,
) -> Optional[LLMImageGenerationModelMetaModel]:
    provider_meta = find_provider_meta(registry, provider_id)
    if provider_meta is None:
        return None

    provider = resolve_provider_plan_meta(provider_meta, provider_plan)
    lowered_model = str(model_id or "").strip().lower()
    for model in provider.image_generation_models:
        if model.id.lower() == lowered_model:
            return model
    return None


def resolve_selected_embedding_model(
    registry: LLMProviderRegistryModel,
    provider_id: str,
    provider_settings: LLMProviderSettings | None,
    model: str,
) -> LLMResolvedEmbeddingModelMetaModel | None:
    """Resolve against this account's catalog. Only an empty choice gets a default."""
    catalog = resolve_provider_model_catalog(registry, provider_id, provider_settings)
    requested = model.strip()
    if requested:
        return next((item for item in catalog.embedding_models if item.id == requested), None)
    return next((item for item in catalog.embedding_models if not item.hidden), None)


def resolve_embedding_dimension(
    model_meta: LLMEmbeddingModelMetaModel | LLMResolvedEmbeddingModelMetaModel | None,
    preferred_dimension: Optional[int],
) -> Optional[int]:
    """Resolve embedding dimension against model-supported dimensions."""
    if model_meta is None:
        return preferred_dimension

    if preferred_dimension is not None and preferred_dimension in model_meta.dimensions:
        return preferred_dimension

    if model_meta.dimensions:
        return model_meta.dimensions[0]
    return preferred_dimension


def _infer_custom_vendor(
    *,
    model_id: str,
    provider_settings: Optional[LLMProviderSettings],
) -> ModelVendor:
    """Pick a sensible default ``ModelVendor`` for a custom-gateway model.

    Used as the base value when the user has not declared a vendor in
    ``model_metadata_overrides``. Model id is the primary signal because
    OneAPI gateways routinely proxy mixed-vendor catalogs under one URL;
    base_url is consulted only when the model id is inconclusive.
    """
    base_url = ""
    if provider_settings is not None:
        chat_service = getattr(getattr(provider_settings, "services", None), "chat", None)
        base_url = (
            getattr(chat_service, "base_url", None)
            or getattr(provider_settings, "base_url", None)
            or ""
        )
    return detect_vendor_from_hints(model_id=model_id, base_url=base_url)


# provider id → default vendor for packaged models that don't declare one.
# This keeps the yaml lean: a vanilla OpenAI provider doesn't need to
# repeat ``vendor: openai`` on every chat model. Custom providers stay
# out of this map — their dialect is decided per-model.
_BUILTIN_PROVIDER_VENDOR: dict[str, ModelVendor] = {
    "openai": ModelVendor.OPENAI,
    "deepseek": ModelVendor.DEEPSEEK,
    "local": ModelVendor.OPENAI,
    "anthropic": ModelVendor.ANTHROPIC,
    "glm": ModelVendor.GLM,
    "dashscope": ModelVendor.DASHSCOPE,
    "grok": ModelVendor.GROK,
    "gemini": ModelVendor.GEMINI,
    "kimi": ModelVendor.KIMI,
    "minimax": ModelVendor.MINIMAX,
    "xiaomimimo": ModelVendor.XIAOMIMIMO,
}


def _builtin_chat_model_vendor(
    *, model: LLMModelMetaModel, provider_id: str
) -> Optional[ModelVendor]:
    """Decide the base vendor for a packaged chat model.

    Order: explicit ``vendor`` on the model > provider-level default > None.
    """
    if model.vendor is not None:
        return model.vendor
    return _BUILTIN_PROVIDER_VENDOR.get(provider_id.lower().strip())


@dataclass(frozen=True)
class _ProviderCatalogResolution:
    provider_type: str
    base_provider_meta: Optional[LLMProviderMetaModel]
    provider_meta: Optional[LLMProviderMetaModel]
    overrides: dict[str, LLMModelMetadataOverrideSettings]
    custom_models: list[str]
    manual_base_capabilities: LLMCapabilitiesSettings
    manual_base_limits: LLMLimitsSettings
    manual_provider_options: dict[str, Any]


def _provider_type_value(provider_settings: Optional[LLMProviderSettings]) -> str:
    if provider_settings is None:
        return ""
    raw_provider_type = getattr(provider_settings, "provider_type", "")
    return str(getattr(raw_provider_type, "value", raw_provider_type) or "").strip().lower()


def _build_provider_catalog_resolution(
    registry: LLMProviderRegistryModel,
    provider_id: str,
    provider_settings: Optional[LLMProviderSettings],
) -> _ProviderCatalogResolution:
    provider_type = _provider_type_value(provider_settings)
    base_provider_meta = find_provider_meta(registry, provider_type or provider_id)
    provider_meta = (
        resolve_provider_plan_meta(base_provider_meta, _provider_plan_value(provider_settings))
        if base_provider_meta is not None
        else None
    )
    manual_base_capabilities = (
        registry.custom_provider.capabilities.model_copy(deep=True)
        if provider_type == "custom"
        else LLMCapabilitiesSettings()
    )
    manual_base_limits = (
        registry.custom_provider.limits.model_copy(deep=True)
        if provider_type == "custom"
        else LLMLimitsSettings()
    )
    manual_provider_options = (
        dict(registry.custom_provider.provider_options_example) if provider_type == "custom" else {}
    )
    return _ProviderCatalogResolution(
        provider_type=provider_type,
        base_provider_meta=base_provider_meta,
        provider_meta=provider_meta,
        overrides=dict(getattr(provider_settings, "model_metadata_overrides", {}) or {}),
        custom_models=list(getattr(provider_settings, "custom_models", []) or []),
        manual_base_capabilities=manual_base_capabilities,
        manual_base_limits=manual_base_limits,
        manual_provider_options=manual_provider_options,
    )


def _add_builtin_chat_models(
    *,
    resolution: _ProviderCatalogResolution,
    chat_models: dict[str, LLMResolvedModelMetaModel],
) -> None:
    if resolution.provider_meta is None:
        return
    provider_id = (
        resolution.base_provider_meta.id
        if resolution.base_provider_meta is not None
        else resolution.provider_meta.id
    )
    for model in resolution.provider_meta.chat_models:
        base_capabilities = LLMCapabilitiesSettings(
            vision=model.capabilities.vision,
            image_output=model.capabilities.image_output,
            tool_calling=model.capabilities.tool_calling,
            reasoning=model.capabilities.reasoning,
            embedding=False,
        )
        chat_models[model.id] = _resolve_chat_model(
            model_id=model.id,
            source="builtin",
            label=model.label,
            capabilities=base_capabilities,
            limits=model.limits,
            cost=model.cost,
            provider_options_example=model.provider_options_example,
            override=resolution.overrides.get(model.id),
            base_vendor=_builtin_chat_model_vendor(
                model=model,
                provider_id=provider_id,
            ),
        )


def _add_builtin_embedding_models(
    *,
    resolution: _ProviderCatalogResolution,
    embedding_models: dict[str, LLMResolvedEmbeddingModelMetaModel],
) -> None:
    if resolution.provider_meta is None:
        return
    for model in resolution.provider_meta.embedding_models:
        base_capabilities = LLMCapabilitiesSettings(
            vision=False,
            image_output=False,
            tool_calling=False,
            reasoning=False,
            embedding=True,
        )
        embedding_models[model.id] = _resolve_embedding_model(
            model_id=model.id,
            source="builtin",
            label=model.label,
            dimensions=model.dimensions,
            capabilities=base_capabilities,
            limits=model.limits,
            cost=model.cost,
            provider_options_example=model.provider_options_example,
            override=resolution.overrides.get(model.id),
        )


def _add_builtin_image_generation_models(
    *,
    resolution: _ProviderCatalogResolution,
    image_generation_models: dict[str, LLMResolvedImageGenerationModelMetaModel],
) -> None:
    if resolution.provider_meta is None:
        return
    for model in resolution.provider_meta.image_generation_models:
        base_capabilities = LLMCapabilitiesSettings(
            vision=False,
            image_output=True,
            tool_calling=False,
            reasoning=False,
            embedding=False,
        )
        image_generation_models[model.id] = _resolve_image_generation_model(
            model_id=model.id,
            source="builtin",
            label=model.label,
            capabilities=base_capabilities,
            limits=LLMLimitsSettings(),
            cost=model.cost,
            provider_options_example=model.provider_options_example,
            override=resolution.overrides.get(model.id),
            supported_sizes=model.supported_sizes,
            supported_qualities=model.supported_qualities,
            supports_seed=model.supports_seed,
            supports_negative_prompt=model.supports_negative_prompt,
            supports_reference=model.supports_reference,
            max_n=model.max_n,
            native_protocol=model.native_protocol,
        )


def _add_manual_chat_model(
    *,
    model_id: str,
    override: Optional[LLMModelMetadataOverrideSettings],
    provider_settings: Optional[LLMProviderSettings],
    resolution: _ProviderCatalogResolution,
    chat_models: dict[str, LLMResolvedModelMetaModel],
) -> None:
    chat_models[model_id] = _resolve_chat_model(
        model_id=model_id,
        source="manual",
        label=model_id,
        capabilities=resolution.manual_base_capabilities,
        limits=resolution.manual_base_limits,
        cost=None,
        provider_options_example=resolution.manual_provider_options,
        override=override,
        base_vendor=_infer_custom_vendor(
            model_id=model_id,
            provider_settings=provider_settings,
        ),
    )


def _add_custom_chat_models(
    *,
    provider_settings: Optional[LLMProviderSettings],
    resolution: _ProviderCatalogResolution,
    chat_models: dict[str, LLMResolvedModelMetaModel],
) -> None:
    for model_id in resolution.custom_models:
        if model_id in chat_models:
            continue
        _add_manual_chat_model(
            model_id=model_id,
            override=resolution.overrides.get(model_id),
            provider_settings=provider_settings,
            resolution=resolution,
            chat_models=chat_models,
        )


def _should_add_override_chat_model(
    model_id: str,
    override: LLMModelMetadataOverrideSettings,
    chat_models: dict[str, LLMResolvedModelMetaModel],
) -> bool:
    return (
        model_id not in chat_models
        and override.capabilities.embedding is not True
        and override.capabilities.image_output is not True
    )


def _add_override_embedding_model(
    *,
    model_id: str,
    override: LLMModelMetadataOverrideSettings,
    chat_models: dict[str, LLMResolvedModelMetaModel],
    embedding_models: dict[str, LLMResolvedEmbeddingModelMetaModel],
    resolution: _ProviderCatalogResolution,
) -> None:
    base_chat_model = chat_models.get(model_id)
    embedding_capabilities = (
        base_chat_model.capabilities.model_copy(deep=True)
        if base_chat_model is not None
        else LLMCapabilitiesSettings(
            vision=False,
            image_output=False,
            tool_calling=False,
            reasoning=False,
            embedding=True,
        )
    )
    embedding_capabilities.embedding = True
    embedding_models[model_id] = _resolve_embedding_model(
        model_id=model_id,
        source=(base_chat_model.source if base_chat_model is not None else "manual"),
        label=(base_chat_model.label if base_chat_model is not None else model_id),
        dimensions=[],
        capabilities=embedding_capabilities,
        limits=(base_chat_model.limits if base_chat_model is not None else LLMLimitsSettings()),
        cost=(base_chat_model.cost if base_chat_model is not None else None),
        provider_options_example=(
            base_chat_model.provider_options_example
            if base_chat_model is not None
            else resolution.manual_provider_options
        ),
        override=override,
    )


def _add_override_models(
    *,
    provider_settings: Optional[LLMProviderSettings],
    resolution: _ProviderCatalogResolution,
    chat_models: dict[str, LLMResolvedModelMetaModel],
    embedding_models: dict[str, LLMResolvedEmbeddingModelMetaModel],
) -> None:
    for model_id, override in resolution.overrides.items():
        if _should_add_override_chat_model(model_id, override, chat_models):
            _add_manual_chat_model(
                model_id=model_id,
                override=override,
                provider_settings=provider_settings,
                resolution=resolution,
                chat_models=chat_models,
            )

        if override.capabilities.embedding is True and model_id not in embedding_models:
            _add_override_embedding_model(
                model_id=model_id,
                override=override,
                chat_models=chat_models,
                embedding_models=embedding_models,
                resolution=resolution,
            )


def resolve_provider_model_catalog(
    registry: LLMProviderRegistryModel,
    provider_id: str,
    provider_settings: Optional[LLMProviderSettings] = None,
) -> LLMResolvedProviderCatalogModel:
    """Resolve provider model metadata by merging registry models with user overrides."""

    resolution = _build_provider_catalog_resolution(
        registry,
        provider_id,
        provider_settings,
    )
    chat_models: dict[str, LLMResolvedModelMetaModel] = {}
    embedding_models: dict[str, LLMResolvedEmbeddingModelMetaModel] = {}
    image_generation_models: dict[str, LLMResolvedImageGenerationModelMetaModel] = {}

    _add_builtin_chat_models(resolution=resolution, chat_models=chat_models)
    _add_builtin_embedding_models(
        resolution=resolution,
        embedding_models=embedding_models,
    )
    _add_builtin_image_generation_models(
        resolution=resolution,
        image_generation_models=image_generation_models,
    )
    _add_custom_chat_models(
        provider_settings=provider_settings,
        resolution=resolution,
        chat_models=chat_models,
    )
    _add_override_models(
        provider_settings=provider_settings,
        resolution=resolution,
        chat_models=chat_models,
        embedding_models=embedding_models,
    )

    return LLMResolvedProviderCatalogModel(
        chat_models=list(chat_models.values()),
        embedding_models=list(embedding_models.values()),
        image_generation_models=list(image_generation_models.values()),
    )


__all__ = [
    "_apply_capability_overrides",
    "_apply_limit_overrides",
    "_default_chat_modalities",
    "_default_embedding_modalities",
    "_default_image_generation_modalities",
    "_resolve_chat_model",
    "_resolve_embedding_model",
    "_resolve_image_generation_model",
    "find_provider_meta",
    "find_provider_plan",
    "require_provider_plan",
    "find_chat_model_meta",
    "find_embedding_model_meta",
    "find_image_generation_model_meta",
    "resolve_provider_plan_meta",
    "resolve_embedding_dimension",
    "resolve_selected_embedding_model",
    "resolve_provider_model_catalog",
]
