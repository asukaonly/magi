"""Secret masking helpers for system configuration payloads."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional, TypeVar

from ... import i18n as core_i18n
from ...config.llm_registry import LLMProviderRegistryModel, find_provider_meta, resolve_provider_plan_meta
from ...config.models import (
    LLMProviderSettings,
    LLMScenario,
    LLMSettings,
    effective_service_api_key,
    effective_service_base_url,
)
from ...llm.connection import provider_registry, resolve_base_url, transport_for

if TYPE_CHECKING:
    from ..routers.config_schemas import LLMProviderConfigModel, SystemConfigModel

_Provider = TypeVar("_Provider", LLMProviderSettings, "LLMProviderConfigModel")

MASKED_SECRET = "***"
_SERVICES = ("chat", "embedding", "image_generation", "tts", "asr")


def mask_api_key(api_key: str) -> str:
    """Replace a configured API key with the write-only sentinel."""
    return MASKED_SECRET if api_key else ""


def is_masked_api_key(api_key: Optional[str]) -> bool:
    """Return True only for explicit masked placeholders from UI payloads."""
    if not api_key:
        return False
    return api_key.strip() == MASKED_SECRET


def mask_system_config_secrets(config: SystemConfigModel) -> SystemConfigModel:
    """Return a response-safe config copy without readable credentials."""
    masked = config.model_copy(deep=True)
    for provider in masked.llm.providers.values():
        provider.api_key = mask_api_key(provider.api_key or "") or None
        for service_name in _SERVICES:
            service = getattr(provider.services, service_name)
            service.api_key = mask_api_key(service.api_key or "") or None

    masked.network.password = mask_api_key(masked.network.password)
    return masked


def normalize_masked_llm_provider_secrets(
    provider_id: str,
    provider: _Provider,
    runtime_config: Any,
) -> _Provider:
    """Replace masked provider credentials with backend-owned stored values."""
    normalized = provider.model_copy(deep=True)
    runtime_provider = runtime_config.llm.providers.get(provider_id)
    if is_masked_api_key(normalized.api_key):
        normalized.api_key = runtime_provider.api_key if runtime_provider is not None else None

    runtime_services = getattr(runtime_provider, "services", None)
    for service_name in _SERVICES:
        service = getattr(normalized.services, service_name)
        if not is_masked_api_key(service.api_key):
            continue
        runtime_service = getattr(runtime_services, service_name, None)
        service.api_key = runtime_service.api_key if runtime_service is not None else None

    return normalized


def llm_settings_have_masked_secrets(settings: LLMSettings) -> bool:
    """Return whether an LLM settings payload contains write-only sentinels."""
    for provider in settings.providers.values():
        if is_masked_api_key(provider.api_key):
            return True
        for service_name in _SERVICES:
            if is_masked_api_key(getattr(provider.services, service_name).api_key):
                return True
    return False


def _matches_saved_destination(
    provider: LLMProviderSettings, name: str, key: str, address: str, account_address: str,
) -> bool:
    """An inherited key may return to the account or a service that already used it."""
    if key == (provider.api_key or "").strip() and address == account_address:
        return True
    service = getattr(provider.services, name)
    saved_address = effective_service_base_url(provider, service).rstrip("/") or account_address
    return key == effective_service_api_key(provider, service) and address == saved_address


def validate_restored_service_key(
    draft: LLMProviderSettings, restored: LLMProviderSettings, saved: LLMProviderSettings | None,
    scenario: LLMScenario, *, registry: LLMProviderRegistryModel | None = None,
) -> None:
    """Bind a write-only credential to its saved transport, plan and service endpoint."""
    service = "embedding" if scenario == LLMScenario.EMBEDDING else "chat"
    if not is_masked_api_key(effective_service_api_key(draft, getattr(draft.services, service))):
        return
    key = effective_service_api_key(restored, getattr(restored.services, service))
    if (
        not key or is_masked_api_key(key) or saved is None
        or saved.provider_type != draft.provider_type
        or saved.provider_plan != draft.provider_plan
        or transport_for(saved) != transport_for(draft)
        or not _matches_saved_destination(
            saved, service, key, resolve_base_url(draft, scenario, registry=registry).rstrip("/"),
            _account_address(saved, registry),
        )
    ):
        raise ValueError(core_i18n.t("llm.providers.models.reenter_key"))


def normalize_masked_llm_settings_secrets(
    settings: LLMSettings,
    runtime_config: Any,
) -> LLMSettings:
    """Restore backend-owned credentials for selected temporary LLM services."""
    normalized = settings.model_copy(deep=True)
    for provider_id, provider in settings.providers.items():
        normalized.providers[provider_id] = normalize_masked_llm_provider_secrets(
            provider_id, provider, runtime_config,
        )
    for scenario in LLMScenario:
        if scenario == LLMScenario.IMAGE_GENERATION:
            continue
        selection = settings.selections.get(scenario.value)
        if selection is None or not selection.provider_id or not selection.model.strip():
            continue
        provider_id = selection.provider_id
        if provider_id in settings.providers:
            validate_restored_service_key(
                settings.providers[provider_id], normalized.providers[provider_id],
                runtime_config.llm.providers.get(provider_id), scenario,
            )
    return normalized


def _account_address(
    provider: LLMProviderSettings, registry: LLMProviderRegistryModel | None = None,
) -> str:
    explicit = (provider.base_url or "").strip()
    if explicit:
        return explicit.rstrip("/")
    meta = find_provider_meta(registry or provider_registry(), provider.provider_type.value)
    if meta is None:
        return ""
    return (resolve_provider_plan_meta(meta, provider.provider_plan).default_base_url or "").rstrip("/")


def _validate_saved_key_destinations(
    submitted: LLMProviderConfigModel, existing: LLMProviderSettings | None,
) -> None:
    """Prevent a save from silently rebinding an existing key to another endpoint."""
    if existing is None:
        return
    shared = is_masked_api_key(submitted.api_key) and bool(existing.api_key)
    if not shared and not any(is_masked_api_key(getattr(submitted.services, name).api_key) for name in _SERVICES):
        return
    previous = LLMProviderSettings.model_validate(existing.model_dump())
    draft = LLMProviderSettings.model_validate(submitted.model_dump())
    same_account = (
        previous.provider_type == draft.provider_type
        and (previous.provider_plan or "").strip().lower() == (draft.provider_plan or "").strip().lower()
        and transport_for(previous) == transport_for(draft)
    )
    before = _account_address(previous)
    after = _account_address(draft)
    if shared and (not same_account or before != after):
        raise ValueError(core_i18n.t("llm.providers.models.reenter_key"))
    for name in _SERVICES:
        old = getattr(previous.services, name)
        new = getattr(draft.services, name)
        uses_shared = (
            shared and not (new.api_key or "").strip()
            and is_masked_api_key(effective_service_api_key(draft, new))
        )
        uses_saved = is_masked_api_key(new.api_key) and (shared or bool(old.api_key))
        if not (uses_saved or uses_shared):
            continue
        key = (previous.api_key or "").strip() if uses_shared else effective_service_api_key(previous, old)
        new_address = effective_service_base_url(draft, new).rstrip("/") or after
        protocol_changed = name == "tts" and old.protocol != new.protocol
        if not same_account or protocol_changed or not _matches_saved_destination(
            previous, name, key, new_address, before,
        ):
            raise ValueError(core_i18n.t("llm.providers.models.reenter_key"))


def normalize_masked_secrets(config: SystemConfigModel, runtime_config: Any) -> SystemConfigModel:
    normalized = config.model_copy(deep=True)

    for provider_id, provider in normalized.llm.providers.items():
        _validate_saved_key_destinations(provider, runtime_config.llm.providers.get(provider_id))
        normalized.llm.providers[provider_id] = normalize_masked_llm_provider_secrets(
            provider_id,
            provider,
            runtime_config,
        )

    if is_masked_api_key(normalized.network.password):
        normalized.network.password = str(getattr(runtime_config.network, "password", "") or "")

    return normalized


__all__ = [
    "MASKED_SECRET",
    "is_masked_api_key",
    "llm_settings_have_masked_secrets",
    "mask_api_key",
    "mask_system_config_secrets",
    "normalize_masked_llm_provider_secrets",
    "normalize_masked_llm_settings_secrets",
    "normalize_masked_secrets",
    "validate_restored_service_key",
]
