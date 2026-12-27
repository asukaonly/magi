"""Public onboarding preconditions and atomic configuration receipts."""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers import config as routes
from magi.api.routers.config_schemas import FullPersonalityConfigModel, LLMProviderConfigModel
from magi.config import loader


def configured_llm(initial):
    import copy
    llm = copy.deepcopy(initial["llm"])
    llm["providers"]["openai"] = LLMProviderConfigModel(api_key="fixture-key").model_dump(mode="json")
    llm["selections"]["core"].update(provider_id="openai", model="fixture-model")
    return llm


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(loader, "get_magi_home", lambda: tmp_path)
    monkeypatch.setattr(loader, "_loader", None)
    monkeypatch.setattr(routes, "_load_full_personality", FullPersonalityConfigModel)
    monkeypatch.setattr(routes, "_refresh_or_initialize_runtime_after_config_update", AsyncMock())
    monkeypatch.setattr(routes, "_enqueue_runtime_channels_refresh_command", AsyncMock())
    app = FastAPI()
    app.include_router(_build_public_router(routes.config_router, _PUBLIC_ROUTE_METHODS["config"]), prefix="/api/config")
    return TestClient(app)


def test_onboarding_scope_ignores_other_settings_and_rejects_stale_drafts(client):
    initial = client.get("/api/config/onboarding-template").json()["data"]["config"]
    payload = {"revision": initial["revision"], "language": "en", "llm": configured_llm(initial)}
    assert len(payload["revision"]) == 64
    routes.save_config({"agent.name": "Other setting"})
    routes.reload_config()
    saved = client.put("/api/config/onboarding-draft", json=payload)
    assert saved.status_code == 200
    assert saved.json()["data"]["revision"] != payload["revision"]
    stale = client.put("/api/config/onboarding-draft", json={**payload, "language": "zh"})
    assert stale.status_code == 409
    assert client.post("/api/config/onboarding-complete", json={"revision": payload["revision"]}).status_code == 409
    assert client.get("/api/config/onboarding-status").json()["data"]["completed"] is False
    assert client.put("/api/config/onboarding-draft", json={"language": "zh", "llm": initial["llm"]}).status_code == 428
    assert client.get("/api/config/").json()["data"]["preferences"]["language"] == "en"
    completed = client.post("/api/config/onboarding-complete", json={"revision": saved.json()["data"]["revision"]})
    assert completed.status_code == 200
    assert client.get("/api/config/onboarding-status").json()["data"]["completed"] is True


@pytest.mark.parametrize("onboarding", [True, False])
def test_save_receipt_is_captured_before_runtime_refresh(client, monkeypatch, onboarding):
    async def later_update(*args, **kwargs):
        routes.save_config({"preferences.language": "zh", "agent.name": "Later writer"})
        routes.reload_config()

    monkeypatch.setattr(routes, "_refresh_or_initialize_runtime_after_config_update", later_update)
    if onboarding:
        initial = client.get("/api/config/onboarding-template").json()["data"]["config"]
        saved = client.put("/api/config/onboarding-draft", json={"revision": initial["revision"], "language": "en", "llm": configured_llm(initial)})
        assert saved.status_code == 200
        assert saved.json()["data"]["preferences"]["language"] == "en"
        current = client.get("/api/config/onboarding-template").json()["data"]["config"]
    else:
        initial = client.get("/api/config/").json()["data"]
        initial["agent"]["name"] = "My saved name"
        saved = client.put("/api/config/", json=initial)
        assert saved.status_code == 200
        assert saved.json()["data"]["agent"]["name"] == "My saved name"
        current = client.get("/api/config/").json()["data"]
    assert current["revision"] != saved.json()["data"]["revision"]
    assert client.get("/api/config/").json()["data"]["agent"]["name"] == "Later writer"


def test_completion_writes_only_product_state_and_keeps_chat_grant(client, monkeypatch):
    """Exercise the real split-file writer with a grant captured at chat admission."""
    import yaml

    from magi.memory.use_context import OWNER_PRIVATE, UseContext

    initial = client.get("/api/config/onboarding-template").json()["data"]["config"]
    draft = client.put("/api/config/onboarding-draft", json={
        "revision": initial["revision"], "language": "en", "llm": configured_llm(initial),
    }).json()["data"]
    routes._refresh_or_initialize_runtime_after_config_update.reset_mock()
    assert loader.save_config({"agent.name": "Saved elsewhere", "network.password": "proxy-secret"})
    grant = UseContext.capture(owner_id="u", sender_ref="u", persona_id="p", purpose="chat",
                               visibility_scope=OWNER_PRIVATE)
    config = loader.get_config()
    config_path = loader.get_config_file_path()
    before = yaml.safe_load(config_path.read_text())
    other_files = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in (
        loader.get_llm_config_file(), loader.get_lifecycle_config_file(), loader.get_plugins_index_file(),
    )}

    def unexpected(*args, **kwargs):
        pytest.fail("Completion must not replace the runtime configuration")

    monkeypatch.setattr(routes, "save_config", unexpected)
    monkeypatch.setattr(routes, "reload_config", unexpected)
    url = "/api/config/onboarding-complete"
    payload = {"revision": draft["revision"]}
    assert client.post(url, json={}).status_code == 428
    for field in ("llm", "language", "communication_language"):
        assert client.post(url, json={**payload, field: {}}).status_code == 422
    completed = client.post(url, json=payload)
    assert completed.status_code == 200
    assert "proxy-secret" not in completed.text and "fixture-key" not in completed.text
    assert "proxy-secret" not in config_path.read_text()
    assert completed.json()["data"]["revision"] != draft["revision"]
    assert completed.json()["data"]["preferences"]["onboarding_completed"] is True
    assert client.post(url, json=payload).status_code == 409
    assert client.get("/api/config/onboarding-status").json()["data"]["completed"] is True
    assert loader.get_loader().get_raw_value("preferences", "onboarding_completed") is True
    before["preferences"]["onboarding_completed"] = True
    assert yaml.safe_load(config_path.read_text()) == before
    for path, original in other_files.items():
        assert (path.stat().st_mtime_ns, path.read_bytes()) == original
    routes._refresh_or_initialize_runtime_after_config_update.assert_not_awaited()
    assert loader.get_config() is config and grant.current()
    # A real reload with identical effective settings still revokes the grant.
    loader.reload_config()
    assert not grant.current()
    assert loader.get_loader().get_raw_value("preferences", "onboarding_completed") is True


def test_completion_rejects_changed_files_and_recovers_after_write_failure(client, monkeypatch):
    url = "/api/config/onboarding-complete"
    payload = {"revision": client.get("/api/config/onboarding-template").json()["data"]["config"]["revision"]}
    current = loader.get_config()
    instance = loader.get_loader()
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError("write failed")

        patch.setattr(instance, "_write_yaml_file", fail)
        assert client.post(url, json=payload).status_code == 500
        assert loader.get_config() is current
        assert not loader.get_loader().get_raw_value("preferences", "onboarding_completed")
    with monkeypatch.context() as patch:
        def modify_after_validation():
            path = loader.get_config_file_path()
            path.write_text(path.read_text() + "\n# concurrently changed\n")
            loader.mark_onboarding_complete()

        patch.setattr(routes, "mark_onboarding_complete", modify_after_validation)
        assert client.post(url, json=payload).status_code == 409
        assert loader.get_config() is not current
        assert not loader.get_loader().get_raw_value("preferences", "onboarding_completed")
    assert client.post(url, json=payload).status_code == 200


def test_preparation_validates_before_and_after_activation(client, monkeypatch):
    from magi.bootstrap import backend

    url = "/api/config/onboarding-prepare"
    initial = client.get("/api/config/onboarding-template").json()["data"]["config"]
    payload = {"revision": initial["revision"]}
    activate = AsyncMock(return_value=False)
    monkeypatch.setattr(backend, "ensure_model_configuration_applied", activate)
    assert client.post(url, json={}).status_code == 428
    assert client.post(url, json={"revision": "stale"}).status_code == 409
    activate.assert_not_awaited()
    assert client.post(url, json=payload).status_code == 503
    activate.assert_awaited_once_with(loader.get_config())
    activate.return_value = True
    prepared = client.post(url, json=payload)
    assert prepared.status_code == 200
    assert prepared.json()["data"]["revision"] == initial["revision"]
    assert not prepared.json()["data"]["preferences"]["onboarding_completed"]

    async def concurrent_write(expected):
        assert loader.save_config({"preferences.language": "en" if initial["preferences"]["language"] != "en" else "zh"})
        return True

    activate.side_effect = concurrent_write
    assert client.post(url, json=payload).status_code == 409
    assert not loader.get_loader().get_raw_value("preferences", "onboarding_completed")
