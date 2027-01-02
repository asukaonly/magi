"""Safety tests for onboarding configuration access and writes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers import config as config_module
from magi.api.routers.config_schemas import LLMProviderConfigModel, SystemConfigModel


@pytest.fixture
def client() -> TestClient:
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

    app = FastAPI()
    app.include_router(
        _build_public_router(config_module.config_router, _PUBLIC_ROUTE_METHODS["config"]),
        prefix="/config",
    )
    return TestClient(app)


def _write_onboarding_state(path: Path, *, completed: bool) -> None:
    path.write_text(
        f"preferences:\n  onboarding_completed: {'true' if completed else 'false'}\n",
        encoding="utf-8",
    )


def _patch_config_path(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(config_module, "get_config_file_path", lambda: path)


def _patch_successful_runtime_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _skip_runtime_refresh(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(
        config_module,
        "_refresh_or_initialize_runtime_after_config_update",
        _skip_runtime_refresh,
    )


def _config_with_provider_key(api_key: str) -> SystemConfigModel:
    config = SystemConfigModel()
    config.llm.providers["openai"] = LLMProviderConfigModel(
        enabled=True,
        provider_type="openai",
        display_name="OpenAI",
        api_key=api_key,
        base_url="https://api.openai.com/v1",
        services={
            "chat": {
                "enabled": True,
                "api_key": api_key,
                "base_url": "https://api.openai.com/v1",
            },
            "embedding": {
                "enabled": True,
                "api_key": api_key,
                "base_url": "https://api.openai.com/v1",
            },
            "image_generation": {
                "enabled": True,
                "api_key": api_key,
                "base_url": "https://api.openai.com/v1",
            },
            "tts": {
                "enabled": True,
                "api_key": api_key,
                "base_url": "https://api.openai.com/v1",
            },
        },
    )
    config.llm.selections["core"].provider_id = "openai"
    config.llm.selections["core"].model = "gpt-5.6"
    return config


def test_onboarding_status_reads_persisted_completion_state(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=True)
    _patch_config_path(monkeypatch, config_path)

    response = client.get("/config/onboarding-status")

    assert response.status_code == 200
    assert response.json()["data"] == {"completed": True}


def test_onboarding_status_treats_missing_config_as_first_run(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "missing-agent.yaml"
    _patch_config_path(monkeypatch, config_path)

    response = client.get("/config/onboarding-status")

    assert response.status_code == 200
    assert response.json()["data"] == {"completed": False}


def test_onboarding_status_rejects_invalid_persisted_config(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    config_path.write_text("preferences: [", encoding="utf-8")
    _patch_config_path(monkeypatch, config_path)

    response = client.get("/config/onboarding-status")

    assert response.status_code == 500


def test_completed_installation_cannot_load_onboarding_template(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=True)
    _patch_config_path(monkeypatch, config_path)
    template_called = False

    def _unexpected_template() -> SystemConfigModel:
        nonlocal template_called
        template_called = True
        return SystemConfigModel()

    monkeypatch.setattr(config_module, "_build_onboarding_template", _unexpected_template)

    response = client.get("/config/onboarding-template")

    assert response.status_code == 409
    assert template_called is False


def test_onboarding_template_recovers_only_masked_backend_llm_draft(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=False)
    _patch_config_path(monkeypatch, config_path)
    calls: list[bool] = []

    def _build_recovered_config(mask_secrets: bool = True) -> SystemConfigModel:
        calls.append(mask_secrets)
        config = _config_with_provider_key(
            "***" if mask_secrets else "sk-draft-secret",
        )
        config.preferences.language = "en"
        config.memory.embedding.mode = "local"
        config.memory.l1.vectors_enabled = False
        config.memory.retention_days = 444
        return config

    monkeypatch.setattr(config_module, "_build_system_config", _build_recovered_config)

    response = client.get("/config/onboarding-template")

    assert response.status_code == 200
    assert calls == [False]
    payload = response.json()["data"]["config"]
    assert payload["preferences"]["language"] == "en"
    assert payload["memory"]["embedding"]["mode"] == "local"
    assert not payload["memory"]["l1"]["vectors_enabled"]
    assert payload["memory"]["retention_days"] != 444
    assert payload["llm"]["providers"]["openai"]["api_key"] == "***"
    for service_name in ("chat", "embedding", "image_generation", "tts"):
        assert payload["llm"]["providers"]["openai"]["services"][service_name][
            "api_key"
        ] == "***"
    assert "sk-draft-secret" not in response.text


def test_onboarding_language_round_trip_conflict_and_sparse_updates(client, monkeypatch):
    import magi.config.loader as loader

    _patch_successful_runtime_refresh(monkeypatch)
    assert loader.save_config({"preferences.onboarding_completed": False})
    snapshot = client.get("/config/onboarding-template").json()["data"]["config"]
    assert snapshot["preferences"]["communication_language"] == "auto"
    payload = {
        "revision": snapshot["revision"], "language": "en",
        "llm": _config_with_provider_key("test-key").llm.model_dump(mode="json"),
        "communication_language": "zh",
    }
    assert client.put("/config/onboarding-draft", json={**payload, "communication_language": "fr"}).status_code == 422
    receipt = client.put("/config/onboarding-draft", json=payload)
    assert receipt.status_code == 200
    monkeypatch.setattr(loader, "_loader", loader.ConfigLoader())
    refreshed = client.get("/config/onboarding-template").json()["data"]["config"]
    assert refreshed["preferences"]["communication_language"] == "zh"
    assert refreshed["preferences"]["language"] == "en"
    assert refreshed["revision"] == receipt.json()["data"]["revision"]

    # A console-only update omitting the conversation preference keeps it.
    del payload["communication_language"]
    payload["revision"] = refreshed["revision"]
    receipt = client.put("/config/onboarding-draft", json=payload)
    assert receipt.json()["data"]["preferences"]["communication_language"] == "zh"
    payload["revision"] = receipt.json()["data"]["revision"]
    assert loader.save_config({"preferences.communication_language": "en"})
    assert client.post("/config/onboarding-complete", json={"revision": payload["revision"]}).status_code == 409
    payload["revision"] = client.get("/config/onboarding-template").json()["data"]["config"]["revision"]
    receipt = client.put("/config/onboarding-draft", json={**payload, "communication_language": "auto"})
    assert receipt.status_code == 200
    completed = client.post("/config/onboarding-complete", json={"revision": receipt.json()["data"]["revision"]})
    assert completed.status_code == 200
    assert completed.json()["data"]["preferences"]["communication_language"] == "auto"


def test_onboarding_draft_only_saves_language_and_llm(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=False)
    _patch_config_path(monkeypatch, config_path)
    captured: dict[str, Any] = {}
    payload = SystemConfigModel()

    monkeypatch.setattr(config_module, "_normalize_masked_secrets", lambda config: config)
    monkeypatch.setattr(
        config_module,
        "save_config",
        lambda updates: captured.update(updates) is None,
    )
    monkeypatch.setattr(config_module, "reload_config", lambda: object())
    build_calls: list[bool] = []

    def _build_saved_config(mask_secrets: bool = True) -> SystemConfigModel:
        build_calls.append(mask_secrets)
        return _config_with_provider_key(
            "***" if mask_secrets else "sk-saved-secret",
        )

    monkeypatch.setattr(config_module, "_build_system_config", _build_saved_config)
    _patch_successful_runtime_refresh(monkeypatch)

    response = client.put(
        "/config/onboarding-draft",
        json={"revision": config_module._build_onboarding_snapshot().revision, "language": "en", "llm": payload.llm.model_dump(mode="json")},
    )

    assert response.status_code == 200
    assert set(captured) == {
        "llm.providers",
        "llm.selections",
        "llm.model_runtime_overrides",
        "preferences.language",
    }
    assert captured["preferences.language"] == "en"
    assert build_calls and not any(build_calls)
    assert response.json()["data"]["llm"]["providers"]["openai"]["api_key"] == (
        "***"
    )
    assert "sk-saved-secret" not in response.text


def test_onboarding_explicitly_cleared_key_is_not_restored(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    current = _config_with_provider_key("sk-old-secret")
    current.llm.providers["openai"].base_url = "https://old.example/v1"
    current.llm.providers["openai"].services.chat.base_url = "https://old.example/v1"
    submitted = _config_with_provider_key("")
    submitted.llm.providers["openai"].base_url = "http://127.0.0.1:11434/v1"
    submitted.llm.providers["openai"].services.chat.base_url = (
        "http://127.0.0.1:11434/v1"
    )
    captured: dict[str, Any] = {}

    monkeypatch.setattr(config_module, "get_config", lambda: current)

    def _build_config(mask_secrets: bool = True) -> SystemConfigModel:
        return submitted.model_copy(deep=True) if mask_secrets else current.model_copy(deep=True)

    monkeypatch.setattr(config_module, "_build_system_config", _build_config)

    async def _capture_persist(**kwargs: Any) -> object:
        updates, proposed = kwargs["prepare_update"]()
        captured["updates"] = updates
        captured["proposed"] = proposed
        return kwargs["read_receipt"]()

    monkeypatch.setattr(config_module, "_persist_config_update", _capture_persist)

    response = client.request(
        "PUT",
        "/config/onboarding-draft",
        json={
            "revision": config_module._build_onboarding_snapshot().revision,
            "language": "en",
            "llm": submitted.llm.model_dump(mode="json"),
        },
    )

    assert response.status_code == 200
    provider_update = captured["updates"]["llm.providers"]["openai"]
    assert provider_update["api_key"] == ""
    for service_name in ("chat", "embedding", "image_generation", "tts"):
        assert provider_update["services"][service_name]["api_key"] == ""
    assert provider_update["base_url"] == "http://127.0.0.1:11434/v1"
    proposed = captured["proposed"]
    assert proposed.llm.providers["openai"].api_key == ""
    for service_name in ("chat", "embedding", "image_generation", "tts"):
        assert getattr(proposed.llm.providers["openai"].services, service_name).api_key == ""
    assert provider_update.get("api_key") != "sk-old-secret"
    assert "preferences.onboarding_completed" not in captured["updates"]


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/config/onboarding-complete"), ("POST", "/config/onboarding-prepare"), ("PUT", "/config/onboarding-draft")],
)
def test_completed_installation_rejects_onboarding_writes_before_persistence(
    client, monkeypatch, tmp_path, method, path
):
    from unittest.mock import Mock

    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=True)
    original = config_path.read_bytes()
    _patch_config_path(monkeypatch, config_path)
    save = Mock(side_effect=AssertionError("Completed onboarding cannot be overwritten"))
    monkeypatch.setattr(config_module, "save_config", save)
    response = client.request(
        method,
        path,
        json={"language": "zh", "llm": SystemConfigModel().llm.model_dump(mode="json")} if method == "PUT" else {},
    )
    assert response.status_code == 409
    save.assert_not_called()
    assert config_path.read_bytes() == original


def test_onboarding_update_rejects_unowned_configuration_fields(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=False)
    _patch_config_path(monkeypatch, config_path)
    payload = SystemConfigModel()

    response = client.put(
        "/config/onboarding-draft",
        json={
            "language": "zh",
            "llm": payload.llm.model_dump(mode="json"),
            "memory": payload.memory.model_dump(mode="json"),
        },
    )

    assert response.status_code == 422


def test_general_config_update_cannot_reset_onboarding_completion(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "agent.yaml"
    _write_onboarding_state(config_path, completed=True)
    _patch_config_path(monkeypatch, config_path)
    submitted = SystemConfigModel(revision="fixture")
    submitted.preferences.onboarding_completed = False
    captured_completed: list[bool] = []

    def _capture_update_paths(config: SystemConfigModel, **_kwargs: Any) -> dict[str, Any]:
        captured_completed.append(config.preferences.onboarding_completed)
        return {}

    async def _skip_runtime_refresh(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(config_module, "_build_update_paths", _capture_update_paths)
    monkeypatch.setattr(config_module, "save_config", lambda _: True)
    monkeypatch.setattr(config_module, "reload_config", lambda: object())
    monkeypatch.setattr(
        config_module,
        "_refresh_or_initialize_runtime_after_config_update",
        _skip_runtime_refresh,
    )
    monkeypatch.setattr(
        config_module,
        "_enqueue_runtime_channels_refresh_command",
        _skip_runtime_refresh,
    )
    monkeypatch.setattr(
        config_module,
        "_build_system_config",
        lambda mask_secrets=True: SystemConfigModel(revision="fixture"),
    )

    response = client.put("/config/", json=submitted.model_dump(mode="json"))

    assert response.status_code == 200
    assert captured_completed == [True]


@pytest.mark.parametrize("path", ["/config/", "/config/onboarding-draft", "/config/embedding-preflight"])
def test_config_writes_refuse_to_move_a_masked_service_key(client, monkeypatch, path):
    current = _config_with_provider_key("saved-test-credential")
    submitted = _config_with_provider_key("***")
    submitted.llm.providers["openai"].services.embedding.base_url = "https://changed.invalid/v1"
    monkeypatch.setattr(config_module, "get_config", lambda: current)
    monkeypatch.setattr(config_module, "_build_system_config", lambda **_: current.model_copy(deep=True))
    monkeypatch.setattr(config_module, "_get_onboarding_completed_or_error", lambda _: False)
    monkeypatch.setattr(config_module, "get_user_preference", lambda *_args: "en")
    current.revision = submitted.revision = "test-revision"

    async def reject_persist(**kwargs):
        kwargs["prepare_update"]()
        pytest.fail("A redirected key reached persistence")

    monkeypatch.setattr(config_module, "_persist_config_update", reject_persist)
    if path.endswith("onboarding-draft"):
        response = client.put(path, json={
            "revision": config_module._build_onboarding_snapshot().revision,
            "language": "en", "llm": submitted.llm.model_dump(mode="json"),
        })
    elif path.endswith("preflight"):
        response = client.post(path, json=submitted.model_dump(mode="json"))
    else:
        response = client.put(path, json=submitted.model_dump(mode="json"))
    assert response.status_code == 400
    assert "saved-test-credential" not in response.text
    assert current.llm.providers["openai"].services.embedding.base_url == "https://api.openai.com/v1"


@pytest.mark.parametrize("service", ["chat", "embedding", "image_generation", "tts", "asr"])
@pytest.mark.parametrize("inherited", [True, False])
def test_masked_service_keys_only_follow_unchanged_endpoints(service, inherited):
    from magi.api.services.config_secrets import mask_system_config_secrets, normalize_masked_secrets

    saved = _config_with_provider_key("stored")
    connection = getattr(saved.llm.providers["openai"].services, service)
    connection.api_key = None if inherited else "dedicated"
    connection.base_url = None
    draft = mask_system_config_secrets(saved)
    current = getattr(draft.llm.providers["openai"].services, service)
    current.base_url = " https://api.openai.com/v1/ "
    normalize_masked_secrets(draft, saved)
    current.base_url = "https://changed.invalid/v1"
    with pytest.raises(ValueError):
        normalize_masked_secrets(draft, saved)
    current.api_key = "replacement"
    normalized = normalize_masked_secrets(draft, saved)
    assert getattr(normalized.llm.providers["openai"].services, service).api_key == "replacement"


def test_plan_switch_requires_replacing_the_previous_account_key():
    from magi.api.services.config_secrets import mask_system_config_secrets, normalize_masked_secrets

    saved = SystemConfigModel()
    saved.llm.providers["work"] = LLMProviderConfigModel(provider_type="glm", api_key="saved")
    draft = mask_system_config_secrets(saved)
    provider = draft.llm.providers["work"]
    provider.display_name = "New name"
    provider.base_url = "https://open.bigmodel.cn/api/paas/v4/"
    assert normalize_masked_secrets(draft, saved).llm.providers["work"].api_key == "saved"
    provider.provider_plan = "codeplan"
    provider.base_url = "https://open.bigmodel.cn/api/coding/paas/v4"
    with pytest.raises(ValueError):
        normalize_masked_secrets(draft, saved)
    provider.api_key = "plan-key"
    assert normalize_masked_secrets(draft, saved).llm.providers["work"].api_key == "plan-key"


@pytest.mark.parametrize("name", ["chat", "embedding", "image_generation", "tts", "asr"])
def test_removing_a_dedicated_key_cannot_expose_the_account_key_to_its_endpoint(name):
    from magi.api.services.config_secrets import mask_system_config_secrets, normalize_masked_secrets

    saved = _config_with_provider_key("shared")
    custom = getattr(saved.llm.providers["openai"].services, name)
    custom.api_key = "dedicated"
    custom.base_url = "https://dedicated.invalid/v1"
    draft = mask_system_config_secrets(saved)
    service = getattr(draft.llm.providers["openai"].services, name)
    service.api_key = " "
    with pytest.raises(ValueError):
        normalize_masked_secrets(draft, saved)

    service.base_url = None
    restored = normalize_masked_secrets(draft, saved).llm.providers["openai"]
    assert restored.api_key == "shared"
    assert not (getattr(restored.services, name).api_key or "").strip()


@pytest.mark.parametrize("dedicated", [True, False])
def test_speech_protocol_defaults_do_not_redirect_masked_credentials(dedicated):
    from magi.api.services.config_secrets import mask_system_config_secrets, normalize_masked_secrets

    stored = _config_with_provider_key("account")
    service = stored.llm.providers["openai"].services.tts
    service.enabled = True
    service.api_key = "speech" if dedicated else None
    service.base_url = None
    draft = mask_system_config_secrets(stored)
    edited = draft.llm.providers["openai"].services.tts
    edited.protocol = "dashscope"
    with pytest.raises(ValueError):
        normalize_masked_secrets(draft, stored)
    edited.api_key = "new"
    restored = normalize_masked_secrets(draft, stored)
    assert restored.llm.providers["openai"].services.tts.api_key == "new"


def test_dropping_a_speech_override_checks_the_native_protocol_address():
    from magi.api.services.config_secrets import mask_system_config_secrets, normalize_masked_secrets

    stored = _config_with_provider_key("account")
    service = stored.llm.providers["openai"].services.tts
    service.protocol = "minimax"
    service.base_url = stored.llm.providers["openai"].base_url
    service.api_key = "speech"
    draft = mask_system_config_secrets(stored)
    draft.llm.providers["openai"].services.tts.base_url = None
    with pytest.raises(ValueError):
        normalize_masked_secrets(draft, stored)
