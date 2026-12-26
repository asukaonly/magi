"""Endpoint routes must be reachable through the product allowlist."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers.channels_bindings import channels_bindings_router
from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
from magi.api.routers.config_schemas import SystemConfigModel
from magi.api.routers.config_update_paths import _preferences_update_paths


def test_discovery_and_configuration_are_public_router_members(monkeypatch):
    endpoint = dict(connection_id="account", contribution_id="telegram", target_id="group", thread_id="topic", device_id=None)
    catalog = SimpleNamespace(
        list_endpoints=AsyncMock(return_value=[dict(endpoint=endpoint, label="Family", capabilities=["message"], available=True)]),
        delivery_preferences=lambda: [endpoint], set_delivery_preferences=AsyncMock(),
    )
    monkeypatch.setattr("magi.api.routers.channel_endpoints._catalog", lambda: catalog)
    app = FastAPI()
    app.include_router(_build_public_router(channels_bindings_router, _PUBLIC_ROUTE_METHODS["channels_bindings"]), prefix="/api/channels")
    with TestClient(app) as client:
        assert client.get("/api/channels/endpoints").json()["endpoints"][0]["endpoint"] == endpoint
        assert client.get("/api/channels/delivery-preferences").json() == {"targets": [endpoint]}
        assert client.put("/api/channels/delivery-preferences", json={"targets": [endpoint]}).status_code == 200
        catalog.set_delivery_preferences.assert_awaited_once_with([endpoint])
        assert client.put("/api/channels/delivery-preferences", json={"targets": [{**endpoint, "target_id": ""}]}).status_code == 422


def test_general_config_cannot_overwrite_destination_preferences():
    updates = _preferences_update_paths(SystemConfigModel())
    assert "preferences" not in updates
    assert "preferences.delivery_targets" not in updates
    assert "preferences.language" in updates


def test_delivery_status_is_reachable_without_exposing_content(monkeypatch):
    from magi.delivery.outbox import DeliveryStatus
    from magi_plugin_sdk.endpoints import EndpointRef

    item = DeliveryStatus("delivery", "message", "session", EndpointRef("account", "telegram", "group"), "uncertain", 1, 200)
    monkeypatch.setattr("magi.api.routers.channel_endpoints._catalog", lambda: SimpleNamespace(delivery_status=AsyncMock(return_value=[item])))
    app = FastAPI()
    app.include_router(_build_public_router(channels_bindings_router, _PUBLIC_ROUTE_METHODS["channels_bindings"]), prefix="/api/channels")
    with TestClient(app) as client:
        response = client.get("/api/channels/delivery-status")
        assert response.status_code == 200
        row, = response.json()["deliveries"]
        assert row["state"] == "uncertain"
        assert "content" not in row and "receipt" not in row


def test_bindings_prefer_a_direct_message_and_never_offer_group_grants(monkeypatch):
    from magi.channels.private_access import owner_reference
    from magi.channels.session_mapper import ChannelSessionMapper
    from magi_plugin_sdk.channels import ChannelSessionMapping

    private = ChannelSessionMapping("tg", "dm", "s1", "local_user", metadata_json='{"external_user_id":"me"}')
    group = ChannelSessionMapping("tg", "room", "s2", "local_user", is_group=True,
                                  metadata_json='{"external_user_id":"me"}')
    other = ChannelSessionMapping("tg", "room2", "s3", "local_user", is_group=True,
                                  metadata_json='{"external_user_id":"other"}')
    mapper = SimpleNamespace(list_all=AsyncMock(return_value=[group, other, private]))
    mapper.list_verification_candidates = lambda: ChannelSessionMapper.list_verification_candidates(mapper)
    module = SimpleNamespace(
        session_mapper=mapper,
        binding_settings_store=SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(auto_approve=True, updated_at_ms=0))),
    )
    monkeypatch.setattr("magi.api.routers.channels_bindings._resolve_channels_module", lambda: module)
    app = FastAPI()
    app.include_router(_build_public_router(channels_bindings_router, _PUBLIC_ROUTE_METHODS["channels_bindings"]), prefix="/api/channels")
    with TestClient(app) as client:
        response = client.get("/api/channels/bindings")
    assert response.status_code == 200
    assert len(response.json()["bindings"]) == 2
    candidates = response.json()["private_bindings"]
    assert len(candidates) == 1
    assert candidates[0]["owner_ref"] == owner_reference(private)
    assert candidates[0]["external_chat_id"] == "dm"


def test_only_valid_receipts_round_trip_through_memory_settings():
    import pytest
    from pydantic import ValidationError
    from magi.api.routers.config_schemas import MemoryConfigModel
    from magi.api.routers.config_update_paths import _memory_update_paths
    from magi.api.routers.config_response_builders import build_memory_config
    from magi.config import get_config

    settings = get_config().model_copy(deep=True)
    assert MemoryConfigModel().external_memory_use == "query_only"
    with pytest.raises(ValidationError):
        MemoryConfigModel(external_memory_use="all")
    settings.agent.memory.external_memory_use = "chat_association"
    refs = ["a" * 64]
    settings.agent.memory.owner_channel_refs = refs
    view = build_memory_config({}, settings)
    assert view.external_memory_use == "chat_association"
    assert _memory_update_paths(SystemConfigModel(memory=view))["agent.memory.external_memory_use"] == "chat_association"
    assert view.owner_channel_refs == refs
    assert _memory_update_paths(SystemConfigModel(memory=view))["agent.memory.owner_channel_refs"] == refs
    for invalid in [["*"], ["local_user"], ["Z" * 64], refs * 65]:
        with pytest.raises(ValidationError):
            MemoryConfigModel(owner_channel_refs=invalid)
