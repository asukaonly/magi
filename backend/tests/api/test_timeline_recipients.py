"""Test the actual configured auxiliary model and the core fallback without network I/O."""

import httpx
import pytest

from _shared.album import CHAT, album as album
from magi.config.models import AppConfig, LLMScenario
from magi.llm.factory import create_scenario_llm_pool


def _config(*, shared_name: bool) -> AppConfig:
    return AppConfig(
        llm={
            "providers": {
                key: {
                    "enabled": True,
                    "provider_type": "custom",
                    "display_name": "Private gateway" if shared_name else label,
                    "services": {
                        "chat": {
                            "api_key": "fake-secret",
                            "base_url": f"https://{key}.invalid/private-account/v1",
                        }
                    },
                    "custom_models": ["shared-model"],
                }
                for key, label in (("studio", "Studio service"), ("home", "Home service"))
            },
            "selections": {
                "auxiliary": {"provider_id": "home", "model": "shared-model"},
                "core": {"provider_id": "studio", "model": "shared-model"},
            },
        }
    )


@pytest.mark.parametrize("shared_name", [True, False])
async def test_consent_identifies_matching_model_names_and_rechecks_the_instance(
    album, monkeypatch, shared_name
):
    client, memory = album

    async def forbid_network(*args, **kwargs):
        raise AssertionError("Previews and stale confirmations cannot dispatch requests")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbid_network)
    config = _config(shared_name=shared_name)
    pool = create_scenario_llm_pool(config)
    memory.scenario_llm_pool = pool
    adapters = []
    offers = []
    try:
        for fallback in (False, True):
            if fallback:
                config.llm.selections.pop("auxiliary")
                pool.refresh(config)
            adapters.append(pool.get(LLMScenario.AUXILIARY))
            result = await client.post("album", json=dict(CHAT, intent="prepare"))
            assert result.status_code == 200
            offer = result.json()["offer"]
            assert offer and not offer["local"]
            assert "shared-model" in offer["recipient"]
            for private in ("fake-secret", "private-account", "https://", ".invalid"):
                assert private not in result.text
            offers.append(offer)
        stale = await client.post(
            "album", json=dict(CHAT, intent="select", token=offers[0]["token"])
        )
        assert stale.status_code == 409
        assert offers[0]["recipient"] != offers[1]["recipient"]
        if shared_name:
            assert "home" in offers[0]["recipient"] and "studio" in offers[1]["recipient"]
        else:
            assert "Home service" in offers[0]["recipient"]
            assert "Studio service" in offers[1]["recipient"]
    finally:
        for adapter in adapters:
            await adapter._client.close()


@pytest.mark.parametrize("nickname", ["https://alice@private.invalid/path?token=fake", "X" * 160])
async def test_unsafe_or_long_nickname_cannot_hide_the_model_name(album, nickname):
    client, memory = album
    config = _config(shared_name=False)
    config.llm.providers["home"].display_name = nickname
    pool = create_scenario_llm_pool(config)
    memory.scenario_llm_pool = pool
    adapter = pool.get(LLMScenario.AUXILIARY)
    try:
        result = await client.post("album", json=dict(CHAT, intent="prepare"))
        assert result.json()["offer"]["recipient"] == "home / shared-model"
        assert "private.invalid" not in result.text and "alice" not in result.text
    finally:
        await adapter._client.close()
