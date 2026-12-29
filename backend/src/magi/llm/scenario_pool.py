"""Scenario-based LLM adapter resolution."""

from __future__ import annotations

from functools import lru_cache
from typing import Callable

from ..config import AppConfig
from ..config.loader import get_llm_provider_registry_file
from ..config.llm_registry import (
    LLMProviderRegistryModel,
    find_provider_meta,
    load_llm_provider_registry,
)
from ..config.llm_registry_model_resolution import find_provider_plan
from ..config.models import LLMProvider
from ..config.models import LLMScenario, LLMSelectionSettings, effective_service_base_url
from .model_context import ModelContextProfile, ResolvedModel, model_context_from_selection

AdapterFactory = Callable[..., object]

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


@lru_cache(maxsize=1)
def _load_provider_registry() -> LLMProviderRegistryModel:
    return load_llm_provider_registry(
        get_llm_provider_registry_file(),
        fallback=LLMProviderRegistryModel(),
    )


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
        self._cache: dict[LLMScenario, object] = {}
        self._adapter_configurators: list[Callable[[object], None]] = []
        self._provider_revision = provider_revision
        self._last_provider_revision: object = None
        self._plugin_provider_available = plugin_provider_available

    def get(self, scenario: LLMScenario) -> object:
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

    def _build_adapter(self, scenario: LLMScenario) -> object:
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
        self._validate_provider_plan_scenario(provider, scenario)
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
        provider_type = self._resolve_runtime_provider_type(provider, selection.model)
        api_key = str(service.api_key or provider.api_key or "").strip()
        base_url = effective_service_base_url(provider, service)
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
        if (
            provider_type == LLMProvider.CUSTOM.value
            and not base_url
            and not plugin_provider
        ):
            raise ValueError(
                f"LLM provider '{selection.provider_id}' is missing a base URL for scenario '{scenario.value}'"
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
        adapter._provider_instance_id = selection.provider_id
        for configurator in self._adapter_configurators:
            configurator(adapter)
        return adapter

    @staticmethod
    def _validate_provider_plan_scenario(
        provider: object, scenario: LLMScenario
    ) -> None:
        provider_plan = str(getattr(provider, "provider_plan", "") or "").strip()
        if not provider_plan:
            return

        provider_type = str(
            getattr(
                getattr(provider, "provider_type", ""),
                "value",
                getattr(provider, "provider_type", ""),
            )
            or ""
        ).strip()
        provider_meta = find_provider_meta(_load_provider_registry(), provider_type)
        plan = (
            find_provider_plan(provider_meta, provider_plan)
            if provider_meta is not None
            else None
        )
        if plan is None:
            raise ValueError(
                f"Unknown LLM provider plan '{provider_plan}' for provider '{provider_type}'"
            )
        if plan.allowed_scenarios is None or scenario in plan.allowed_scenarios:
            return

        raise ValueError(
            f"LLM provider plan '{provider_plan}' does not allow scenario '{scenario.value}'"
        )

    def _selection_for_scenario(self, scenario: LLMScenario) -> object | None:
        return scenario_selection(self._config, scenario)

    @staticmethod
    def _resolve_runtime_provider_type(
        provider: object, selected_model: str | None = None
    ) -> str:
        """Pick the adapter ``provider_type`` for ``create_llm_adapter``.

        For non-custom providers this is just the declared ``provider_type``.
        For custom providers we look at ``api_format`` to decide which
        adapter (OpenAI or Anthropic transport) to use; vendor-specific
        dialects (reasoning payload shape, tool-calling format, ...) are
        no longer baked into the provider name. The runtime picks them
        up later from ``ModelVendor`` declared on the resolved model meta
        (with a model-id-based heuristic as a last-resort default).
        """
        del selected_model  # vendor inference moved to ProviderBridgeOptionsMixin
        provider_type = str(
            getattr(
                getattr(provider, "provider_type", ""),
                "value",
                getattr(provider, "provider_type", ""),
            )
        )
        if provider_type != LLMProvider.CUSTOM.value:
            return provider_type

        api_format = (
            str(getattr(provider, "api_format", "") or "openai").strip().lower()
        )
        if api_format == "anthropic":
            return LLMProvider.ANTHROPIC.value
        if api_format == "openai":
            # Custom OpenAI-compatible gateway. Keep ``custom`` as the
            # adapter-level provider name; ProviderBridgeOptionsMixin
            # resolves the actual vendor (and therefore the reasoning
            # dialect) per-model from the resolved registry / overrides
            # / model-id heuristic, not from this string.
            return LLMProvider.CUSTOM.value

        raise ValueError(
            f"Unsupported custom provider api_format: {getattr(provider, 'api_format', None)}"
        )
