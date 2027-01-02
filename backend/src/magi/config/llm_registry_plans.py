"""Resolve provider and subscription metadata for the selected scenario."""

from __future__ import annotations

from typing import Optional

from .llm_registry_models import LLMProviderMetaModel, LLMProviderPlanModel, LLMProviderRegistryModel
from .models import LLMScenario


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
