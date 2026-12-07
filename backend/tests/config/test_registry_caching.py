from unittest.mock import patch

import pytest

from magi.config import yaml_registry
from magi.config.cross_encoder_registry import load_cross_encoder_registry
from magi.config.llm_registry import LLMProviderRegistryModel, load_llm_provider_registry
from magi.config.local_embedding_registry import load_local_embedding_registry


@pytest.mark.parametrize("load,field", [
    (lambda path: load_llm_provider_registry(path, fallback=LLMProviderRegistryModel()), "providers"),
    (load_local_embedding_registry, "models"),
    (load_cross_encoder_registry, "models"),
])
def test_registry_reuses_parse_until_file_changes(tmp_path, load, field):
    path = tmp_path / "registry.yaml"
    path.write_text(f"{field}: []")
    with patch.object(yaml_registry, "safe_load_yaml", wraps=yaml_registry.safe_load_yaml) as parse:
        original = load(path)
        assert load(path) is original
        assert parse.call_count == 1
        path.write_text(f"{field}: [{{id: replacement}}]")
        refreshed = load(path)
        assert [item.id for item in getattr(refreshed, field)] == ["replacement"]
        assert parse.call_count == 2


def test_missing_and_invalid_registry_use_current_fallback(tmp_path):
    path = tmp_path / "registry.yaml"
    for content in (None, "[unclosed"):
        if content:
            path.write_text(content)
        fallback = LLMProviderRegistryModel()
        assert load_llm_provider_registry(path, fallback=fallback) is fallback
        assert load_local_embedding_registry(path).models == []
        assert load_cross_encoder_registry(path).models == []
