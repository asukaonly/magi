import json
from types import SimpleNamespace

import pytest

from magi.config.memory_models import PrivacyFilterSettings
from magi.memory.model_egress import MemoryModelEgress


@pytest.mark.parametrize("field", ["metadata", "metadata_json"])
def test_source_domain_cannot_be_overridden_by_another_metadata_view(field):
    policy = MemoryModelEgress(
        is_local=False, settings=PrivacyFilterSettings(blocked_domain_patterns=["restricted.test"])
    )
    source = {
        "content": "ordinary reading group notes",
        "metadata": {"domain": "public.test"},
        "metadata_json": json.dumps({"domain": "public.test"}),
    }
    restricted = {"domain": "journal.restricted.test"}
    source[field] = json.dumps(restricted) if field == "metadata_json" else restricted
    assert policy.prepare_record(source) is None


@pytest.mark.parametrize("endpoint", [None, "https://remote.example", "http://127.0.0.1"])
def test_explicit_flag_survives_disabled_auto_rules(endpoint, monkeypatch):
    monkeypatch.setattr(
        "magi.memory.model_egress.resolve_privacy_filter_settings",
        lambda: PrivacyFilterSettings(enabled=False),
    )
    policy = MemoryModelEgress.for_adapter(SimpleNamespace(base_url=endpoint))
    source = {"content": "the red notebook", "metadata": {"exclude_from_llm": True}}
    assert policy.prepare_record(source) == (source if endpoint == "http://127.0.0.1" else None)


def test_cloud_evaluates_whole_sources_and_masks_remaining_input_without_mutating_local_data():
    token = "sk-test-syntheticfixture01234"
    policy = MemoryModelEgress(is_local=False, settings=PrivacyFilterSettings())
    assert policy.prepare_record({"content": f"My reading group token is {token}"}) is None
    source = {"content": "reading group", "metadata": {"extra": {"note": token}}}
    view = policy.prepare_record(source)
    assert view is not None and view["content"] == "reading group"
    assert token not in str(view)
    assert source["metadata"]["extra"]["note"] == token
    prompt = policy.prepare_text(f"Reading group draft using {token}")
    assert prompt is not None and "Reading group draft" in prompt and token not in prompt


def test_cloud_masks_named_credential_fields_even_when_their_values_have_no_pattern():
    source = {
        "account": {"password": "blue notebook"},
        "accessToken": "reading club",
        "input_tokens": 25,
    }
    cloud = MemoryModelEgress(is_local=False, settings=PrivacyFilterSettings())
    assert cloud.prepare_record(source) == {
        "account": {"password": "[REDACTED]"},
        "accessToken": "[REDACTED]",
        "input_tokens": 25,
    }
    local = MemoryModelEgress(is_local=True, settings=cloud.settings)
    assert local.prepare_record(source)["account"]["password"] == "blue notebook"
