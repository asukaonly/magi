"""Dedicated LLM catalog and provider utility APIs."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ... import i18n as core_i18n
from ...config import get_config
from ...config.llm_registry import (
    LLMCustomProviderMetaModel,
    LLMProviderCatalogEntryModel,
    LLMProviderRegistryModel,
    build_provider_catalog,
    resolve_provider_model_catalog,
)
from ...config.models import LLMProviderSettings, LLMScenario, LLMSelectionSettings
from ...llm.connection import resolve_base_url, transport_for
from ...core.logger import get_logger
from ..services.config_secrets import is_masked_api_key, normalize_masked_llm_provider_secrets
from ..services.llm_plugin_providers import (
    PluginModelProviderCatalogEntry,
    list_plugin_model_providers,
)
from .config_schemas import (
    LLMProviderConfigModel,
    LLMProviderConnectionConfigModel,
    LLMProviderServicesConfigModel,
)
from ..services.llm_testing_service import (
    DiscoverLLMModelsApiResponseModel,
    DiscoverLLMModelsResponseModel,
    DiscoverLLMModelsRequestModel,
    TestLLMProviderApiResponseModel,
    TestLLMProviderResponseModel,
    TestLLMProviderRequestModel,
    get_llm_provider_registry as _load_llm_provider_registry,
    discover_provider_models as _discover_provider_models,
    ProviderActionRequest,
    test_llm_provider_connection as _test_llm_provider_connection,
)

llm_router = APIRouter()
logger = get_logger(__name__)


class LLMProviderCatalogDataModel(BaseModel):
    providers: list[LLMProviderCatalogEntryModel] = Field(default_factory=list)
    shadowed_templates: dict[str, LLMProviderCatalogEntryModel] = Field(default_factory=dict)
    plugin_providers: list[PluginModelProviderCatalogEntry] = Field(default_factory=list)


class LLMProviderCatalogResponseModel(BaseModel):
    success: bool
    message: str
    data: Optional[LLMProviderCatalogDataModel] = None


class LLMProviderCatalogResolveRequestModel(BaseModel):
    providers: dict[str, LLMProviderConfigModel] = Field(default_factory=dict)


class LLMCustomProviderTemplateDataModel(BaseModel):
    template: LLMCustomProviderMetaModel
    defaults: LLMProviderConfigModel


class LLMCustomProviderTemplateResponseModel(BaseModel):
    success: bool
    message: str
    data: Optional[LLMCustomProviderTemplateDataModel] = None


def _build_custom_provider_defaults(
    registry_meta: LLMCustomProviderMetaModel,
) -> LLMProviderConfigModel:
    return LLMProviderConfigModel(
        enabled=True,
        provider_type="custom",
        display_name=registry_meta.display_name or "",
        api_key="",
        base_url="",
        services=LLMProviderServicesConfigModel(
            chat=LLMProviderConnectionConfigModel(enabled=True, api_key="", base_url=""),
            embedding=LLMProviderConnectionConfigModel(enabled=False, api_key="", base_url=""),
        ),
        api_format="openai",
        custom_models=[],
        custom_default_model="",
        model_metadata_overrides={},
    )


def _catalog_data(
    registry: LLMProviderRegistryModel,
    providers: dict[str, LLMProviderSettings],
    selections: dict[str, LLMSelectionSettings],
) -> LLMProviderCatalogDataModel:
    """Include pristine defaults only where an instance occupies a template ID."""
    shadowed = [item for item in registry.providers if item.id in providers]
    templates = build_provider_catalog(registry.model_copy(update={"providers": shadowed}))
    return LLMProviderCatalogDataModel(
        providers=build_provider_catalog(registry, providers, selections=selections),
        shadowed_templates={template.id: template for template in templates},
        plugin_providers=list_plugin_model_providers(),
    )


@llm_router.get("/providers/catalog", response_model=LLMProviderCatalogResponseModel)
async def get_llm_provider_catalog():
    registry = _load_llm_provider_registry()
    runtime_config = get_config()
    data = _catalog_data(registry, runtime_config.llm.providers, runtime_config.llm.selections)
    return LLMProviderCatalogResponseModel(
        success=True,
        message=core_i18n.t("llm.providers.catalog.loaded", fallback="LLM provider catalog loaded"),
        data=data,
    )


@llm_router.post("/providers/catalog", response_model=LLMProviderCatalogResponseModel)
async def resolve_llm_provider_catalog(payload: LLMProviderCatalogResolveRequestModel):
    registry = _load_llm_provider_registry()
    provider_settings_by_id = {
        provider_id: LLMProviderSettings.model_validate(provider.model_dump(mode="json"))
        for provider_id, provider in payload.providers.items()
    }
    data = _catalog_data(registry, provider_settings_by_id, get_config().llm.selections)
    return LLMProviderCatalogResponseModel(
        success=True,
        message=core_i18n.t(
            "llm.providers.catalog.resolved", fallback="LLM provider catalog resolved"
        ),
        data=data,
    )


@llm_router.get("/providers/custom-template", response_model=LLMCustomProviderTemplateResponseModel)
async def get_llm_custom_provider_template():
    registry = _load_llm_provider_registry()
    return LLMCustomProviderTemplateResponseModel(
        success=True,
        message=core_i18n.t(
            "llm.providers.custom_template.loaded", fallback="LLM custom provider template loaded"
        ),
        data=LLMCustomProviderTemplateDataModel(
            template=registry.custom_provider,
            defaults=_build_custom_provider_defaults(registry.custom_provider),
        ),
    )


def _action_provider(
    payload: ProviderActionRequest, scenario: LLMScenario, registry: LLMProviderRegistryModel
) -> LLMProviderSettings:
    """Only reuse the saved credential for its existing account, service and destination."""
    runtime = get_config()
    draft = payload.provider
    service = draft.services.embedding if scenario == LLMScenario.EMBEDDING else draft.services.chat
    if not service.enabled:
        raise HTTPException(status_code=400, detail=core_i18n.t("llm.providers.models.service_disabled"))
    try:
        address = resolve_base_url(draft, scenario, registry=registry)
        protocol = transport_for(draft)
        masked = is_masked_api_key((service.api_key or draft.api_key or "").strip())
        saved_key = None
        if masked:
            saved = runtime.llm.providers.get(payload.provider_id)
            if (
                saved is None
                or saved.provider_type != draft.provider_type
                or saved.provider_plan != draft.provider_plan
                or transport_for(saved) != protocol
                or resolve_base_url(saved, scenario, registry=registry).rstrip("/") != address.rstrip("/")
            ):
                raise ValueError(core_i18n.t("llm.providers.models.reenter_key"))
            saved_service = saved.services.embedding if scenario == LLMScenario.EMBEDDING else saved.services.chat
            saved_key = (saved_service.api_key or saved.api_key or "").strip()
        normalized = normalize_masked_llm_provider_secrets(
            payload.provider_id, LLMProviderConfigModel.model_validate(draft.model_dump(mode="json")), runtime
        )
        provider = LLMProviderSettings.model_validate(normalized.model_dump())
        target = provider.services.embedding if scenario == LLMScenario.EMBEDDING else provider.services.chat
        target.api_key = (target.api_key or provider.api_key or "").strip()
        if masked and (not target.api_key or target.api_key != saved_key):
            raise ValueError(core_i18n.t("llm.providers.models.reenter_key"))
        target.base_url = address
        if not (provider.base_url or "").strip():
            provider.base_url = address
        return provider
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@llm_router.post("/providers/discover-models", response_model=DiscoverLLMModelsApiResponseModel)
async def discover_llm_provider_models(payload: DiscoverLLMModelsRequestModel):
    registry = _load_llm_provider_registry()
    scenario = LLMScenario.EMBEDDING if payload.service == "embedding" else LLMScenario.CORE
    provider = _action_provider(payload, scenario, registry)
    service = getattr(provider.services, payload.service)
    protocol = "anthropic" if transport_for(provider) == "anthropic" else "openai"
    candidates = await _discover_provider_models(service.base_url, service.api_key, protocol, payload.service)
    catalog = resolve_provider_model_catalog(registry, payload.provider_id, provider)
    vectors = {model.id for model in catalog.embedding_models}
    chat = {model.id for model in catalog.chat_models if not model.capabilities.embedding}
    images = {model.id for model in catalog.image_generation_models}
    excluded = (vectors | images) if payload.service == "chat" else (chat | images) - vectors
    models = [model_id for model_id in candidates if model_id not in excluded]
    return DiscoverLLMModelsApiResponseModel(
        success=True,
        message=core_i18n.t(
            "llm.providers.models.discovered", fallback="LLM provider models discovered"
        ),
        data=DiscoverLLMModelsResponseModel(
            models=models, default_model=models[0] if models else None
        ),
    )


@llm_router.post("/providers/test", response_model=TestLLMProviderApiResponseModel)
async def test_llm_provider_connection(payload: TestLLMProviderRequestModel):
    provider_payload = _action_provider(payload, LLMScenario.CORE, _load_llm_provider_registry())
    try:
        result = await _test_llm_provider_connection(
            payload.provider_id,
            provider_payload,
            payload.model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to test LLM provider connection")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return TestLLMProviderApiResponseModel(
        success=True,
        message=core_i18n.t(
            "llm.providers.connection.succeeded", fallback="LLM provider connection succeeded"
        ),
        data=TestLLMProviderResponseModel(**result),
    )
