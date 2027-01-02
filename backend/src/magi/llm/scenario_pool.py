"""Scenario-based LLM adapter resolution."""

from __future__ import annotations

from typing import Callable

from ..config import AppConfig
from ..config.models import LLMProvider, LLMScenario, LLMSelectionSettings, effective_service_api_key
from .base import LLMAdapter
from .connection import bind_model_settings, resolve_base_url, transport_for
from .model_context import ModelContextProfile, ResolvedModel, model_context_from_selection

AdapterFactory = Callable[..., LLMAdapter]

_OPTIONAL_SCENARIO_FALLBACKS = {
    LLMScenario.AUXILIARY: LLMScenario.CORE,
    LLMScenario.MEMORY_SUMMARIZER: LLMScenario.CORE,
    LLMScenario.TIMELINE_DIARY_NARRATIVE: LLMScenario.CORE,
}


def scenario_selection(config: AppConfig, scenario: LLMScenario) -> LLMSelectionSettings | None:
    """Resolve the configured selection without constructing an adapter."""
    selection = config.llm.selections.get(scenario.value)
    if selection is not None and str(getattr(selection, "model", "") or "").strip():
        return selection
    fallback = _OPTIONAL_SCENARIO_FALLBACKS.get(scenario)
    if fallback is None:
        return None
    return config.llm.selections.get(fallback.value)


class ScenarioLLMPool:
    """Resolves and caches LLM adapters by runtime scenario."""

    def __init__(
        self,
        *,
        config: AppConfig,
        adapter_factory: AdapterFactory,
        provider_revision: Callable[[], object] | None = None,
        plugin_provider_available: Callable[[str], bool] | None = None,
    ) -> None:
        self._config = config
        self._adapter_factory = adapter_factory
        self._cache: dict[LLMScenario, LLMAdapter] = {}
        self._adapter_configurators: list[Callable[[object], None]] = []
        self._provider_revision = provider_revision
        self._last_provider_revision: object = None
        self._plugin_provider_available = plugin_provider_available

    def get(self, scenario: LLMScenario) -> LLMAdapter:
        revision = self._provider_revision() if self._provider_revision else None
        if revision != self._last_provider_revision:
            self._cache.clear()
            self._last_provider_revision = revision
        if scenario not in self._cache:
            adapter = self._build_adapter(scenario)
            adapter.model_context = self._context_for_scenario(scenario)
            self._cache[scenario] = adapter
        return self._cache[scenario]

    def resolve(self, scenario: LLMScenario) -> ResolvedModel:
        """Resolve an adapter together with the limits of its selected model."""
        return ResolvedModel(adapter=self.get(scenario), context=self._context_for_scenario(scenario))

    def _context_for_scenario(self, scenario: LLMScenario) -> ModelContextProfile:
        selection = self._selection_for_scenario(scenario)
        if selection is None:
            raise ValueError(f"Missing LLM selection for scenario '{scenario.value}'")
        return model_context_from_selection(selection)

    def refresh(self, config: AppConfig) -> None:
        self._config = config
        self._cache.clear()

    def provider_instance_label(self, instance_id: str) -> str:
        """Use the configured provider name, disambiguating duplicate names by instance."""
        providers = self._config.llm.providers
        provider = providers.get(instance_id)
        name = provider.display_name.strip() if provider else ""
        if not name or name == instance_id:
            return instance_id
        if any(
            key != instance_id and item.display_name.strip().casefold() == name.casefold()
            for key, item in providers.items()
        ):
            return f"{name} ({instance_id})"
        return name

    def add_adapter_configurator(self, configurator: Callable[[object], None]) -> None:
        self._adapter_configurators.append(configurator)
        for adapter in self._cache.values():
            configurator(adapter)

    def _build_adapter(self, scenario: LLMScenario) -> LLMAdapter:
        selection = self._selection_for_scenario(scenario)
        if selection is None:
            raise ValueError(f"Missing LLM selection for scenario '{scenario.value}'")

        if (
            self._plugin_provider_available is not None
            and self._plugin_provider_available(selection.provider_id)
        ):
            if scenario == LLMScenario.EMBEDDING:
                raise ValueError("Plugin model providers do not implement embeddings")
            adapter = self._adapter_factory(
                provider_type=selection.provider_id,
                api_key="",
                model=selection.model,
                timeout=self._config.llm.timeout,
            )
            adapter._provider_instance_id = selection.provider_id
            for configurator in self._adapter_configurators:
                configurator(adapter)
            return adapter

        provider = self._config.llm.providers.get(selection.provider_id)
        if provider is None:
            raise ValueError(
                f"LLM scenario '{scenario.value}' references unknown provider '{selection.provider_id}'"
            )
        if not provider.enabled:
            raise ValueError(
                f"LLM scenario '{scenario.value}' references disabled provider '{selection.provider_id}'"
            )
        base_url = resolve_base_url(provider, scenario)
        service = (
            provider.services.embedding
            if scenario == LLMScenario.EMBEDDING
            else provider.services.chat
        )
        service_label = "embedding" if scenario == LLMScenario.EMBEDDING else "chat"
        if not service.enabled:
            raise ValueError(
                f"LLM provider '{selection.provider_id}' has {service_label} service disabled for scenario '{scenario.value}'"
            )
        provider_type = transport_for(provider)
        api_key = effective_service_api_key(provider, service)
        plugin_provider = (
            self._plugin_provider_available is not None
            and self._plugin_provider_available(provider_type)
        )
        if (
            not api_key
            and provider_type != LLMProvider.CUSTOM.value
            and not plugin_provider
        ):
            raise ValueError(
                f"LLM provider '{selection.provider_id}' is missing an API key for scenario '{scenario.value}'"
            )
        proxy_url = (
            self._config.network.proxy_url()
            if hasattr(self._config, "network")
            else None
        )
        adapter_kwargs = {
            "provider_type": provider_type,
            "api_key": api_key,
            "model": selection.model,
            "base_url": base_url,
            "timeout": self._config.llm.timeout,
            "embedding_dimension": (
                selection.embedding_dimension
                if scenario == LLMScenario.EMBEDDING
                else None
            ),
            "proxy_url": proxy_url,
        }
        provider_plan = (
            str(getattr(provider, "provider_plan", "") or "").strip() or None
        )
        if provider_plan:
            adapter_kwargs["provider_plan"] = provider_plan
        adapter = self._adapter_factory(**adapter_kwargs)
        bind_model_settings(adapter, provider, selection.provider_id, selection.model)
        for configurator in self._adapter_configurators:
            configurator(adapter)
        return adapter

    def _selection_for_scenario(self, scenario: LLMScenario) -> LLMSelectionSettings | None:
        return scenario_selection(self._config, scenario)
