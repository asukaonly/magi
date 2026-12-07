"""YAML loading helpers for the LLM provider registry."""

from __future__ import annotations

from pathlib import Path

import yaml

from .yaml_registry import RegistryCache

from .llm_registry_models import LLMProviderRegistryModel


_cache = RegistryCache(LLMProviderRegistryModel.model_validate)


def clear_llm_provider_registry_cache() -> None:
    _cache.clear()


def load_llm_provider_registry(path: Path, *, fallback: LLMProviderRegistryModel) -> LLMProviderRegistryModel:
    """Load provider registry from YAML, falling back to a default registry on failure."""
    try:
        return _cache.load(path)
    except (OSError, ValueError, TypeError, yaml.YAMLError):
        return fallback
