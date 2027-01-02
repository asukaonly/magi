"""Tests for config security-status, privacy-filter dry-run, and default/empty persistence."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers import config as config_module
from magi.api.routers.config import config_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.config.loader import get_config, reload_config, save_config
from magi.config.memory_models import (
    DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS,
    DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS,
)
from magi.core.secret_store import SecretStorageStatus


def _public_config_client() -> TestClient:
    app = FastAPI()
    public_router = _build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"])
    app.include_router(public_router, prefix="/api/config")
    return TestClient(app)


class _StubSecretStore:
    def __init__(self, status: SecretStorageStatus) -> None:
        self._status = status

    def status(self) -> SecretStorageStatus:
        return self._status


class TestConfigPrivacyRoutes:
    def test_routes_are_allowlisted_on_public_config_router(self) -> None:
        public_router = _build_public_router(config_router, _PUBLIC_ROUTE_METHODS["config"])
        paths = {route.path for route in public_router.routes}
        assert "/security-status" in paths
        assert "/privacy-filter/test" in paths

    def test_security_status_reports_secret_store_and_privacy_defaults(self, monkeypatch) -> None:
        monkeypatch.setattr(
            config_module,
            "get_secret_store",
            lambda: _StubSecretStore(
                SecretStorageStatus(
                    backend="macos_keychain",
                    secure=True,
                    detail="macOS Keychain Services active",
                )
            ),
        )
        client = _public_config_client()
        response = client.get("/api/config/security-status")
        assert response.status_code == 200
        body = response.json()
        assert body["success"] is True
        data = body["data"]
        assert data["secret_storage"] == {
            "backend": "macos_keychain",
            "secure": True,
            "detail": "macOS Keychain Services active",
        }
        assert data["privacy_filter_enabled"] is True
        assert data["default_action"] in ("local_only", "drop")
        assert data["redact_cloud_egress"] is True
        assert data["default_blocked_domain_patterns"] == list(DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS)
        assert data["default_blocked_path_patterns"] == list(DEFAULT_PRIVACY_BLOCKED_PATH_PATTERNS)

    def test_privacy_filter_dry_run_matches_domain_and_reports_not_ingested_for_drop(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: False)
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={
                "url": "https://portal.mybank.example/accounts",
                "privacy_filter": {
                    "enabled": True,
                    "default_action": "drop",
                    "blocked_domain_patterns": ["*bank.*"],
                    "blocked_path_patterns": [],
                    "redact_cloud_egress": True,
                },
            },
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["action"] == "drop"
        assert data["matched_rule"] == "*bank.*"
        assert data["reason"] == "blocked_domain_pattern"
        assert data["evaluated_rules"] == "draft"
        assert data["cloud_egress_outcome"] == "not_ingested"
        assert data["was_redacted"] is False
        assert data["redacted_text"] == ""

    def test_local_only_match_reports_blocked_local_only_without_misleading_redaction(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: False)
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={
                "path": "/Users/alice/.ssh/id_ed25519",
                "sample_text": "Using token sk-live-1234567890abcdef for deploy",
                "privacy_filter": {
                    "enabled": True,
                    "default_action": "local_only",
                    "blocked_domain_patterns": [],
                    "blocked_path_patterns": ["*/.ssh/*"],
                    "redact_cloud_egress": True,
                },
            },
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["action"] == "local_only"
        assert data["matched_rule"] == "*/.ssh/*"
        assert data["cloud_egress_outcome"] == "blocked_local_only"
        assert data["was_redacted"] is False
        assert data["redacted_text"] == ""

    def test_disabled_filter_never_claims_cloud_redaction_even_if_redact_toggle_is_on(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: False)
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={
                "sample_text": "Using token sk-live-1234567890abcdef for deploy",
                "privacy_filter": {
                    "enabled": False,
                    "default_action": "local_only",
                    "blocked_domain_patterns": [],
                    "blocked_path_patterns": [],
                    "redact_cloud_egress": True,
                },
            },
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["action"] == "allow"
        assert data["cloud_egress_outcome"] == "sent_unchanged"
        assert data["was_redacted"] is False
        assert "sk-live-1234567890abcdef" in data["redacted_text"]

    def test_local_chat_llm_reports_local_chat_model_without_cloud_redaction(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: True)
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={
                "url": "https://example.com/public",
                "privacy_filter": {
                    "enabled": True,
                    "default_action": "local_only",
                    "blocked_domain_patterns": [],
                    "blocked_path_patterns": [],
                    "redact_cloud_egress": True,
                },
            },
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["action"] == "allow"
        assert data["chat_llm_is_local"] is True
        assert data["cloud_egress_outcome"] == "local_chat_model"
        assert data["was_redacted"] is False

    @pytest.mark.parametrize("local", [True, False])
    def test_url_credentials_restrict_ingestion_before_chat_redaction(self, monkeypatch, local) -> None:
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: local)
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={
                "url": "https://example.com/?api_key=sk-live-1234567890abcdef",
                "privacy_filter": {
                    "enabled": True,
                    "default_action": "local_only",
                    "blocked_domain_patterns": [],
                    "blocked_path_patterns": [],
                    "redact_cloud_egress": True,
                },
            },
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["action"] == "local_only"
        assert data["cloud_egress_outcome"] == "blocked_local_only"
        assert data["was_redacted"] is False
        assert data["redacted_text"] == ""

    @pytest.mark.parametrize(("provider_type", "default_url", "chat_url", "endpoint", "expected"), [
        ("openai", "http://127.0.0.1:11434/v1", "https://cloud.example/v1", "https://cloud.example/v1", "sent_unchanged"),
        ("local", "http://127.0.0.1:11434/v1", "https://cloud.example/v1", "https://cloud.example/v1", "sent_unchanged"),
        ("local", "", "", None, "sent_unchanged"),
        ("custom", " ", " ", None, "sent_unchanged"),
        ("openai", "", " ", "https://api.openai.com/v1", "sent_unchanged"),
        ("openai", "http://localhost:4111/v1", " ", "http://localhost:4111/v1", "local_chat_model"),
        ("openai", "https://cloud.example/v1", "http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1", "local_chat_model"),
    ])
    def test_dry_run_uses_the_actual_chat_endpoint(
        self, monkeypatch, provider_type, default_url, chat_url, endpoint, expected
    ):
        from unittest.mock import Mock

        from magi.config.models import AppConfig, LLMScenario
        from magi.llm.scenario_pool import ScenarioLLMPool

        cfg = AppConfig.model_validate({"llm": {
            "selections": {"core": {"provider_id": "test", "model": "test-model"}},
            "providers": {"test": {"provider_type": provider_type, "api_key": "test",
                                   "base_url": default_url, "services": {"chat": {"base_url": chat_url}}}},
        }})
        monkeypatch.setattr("magi.memory.privacy_filter.get_config", lambda: cfg)
        factory = Mock(side_effect=lambda **kwargs: SimpleNamespace(**kwargs))
        pool = ScenarioLLMPool(config=cfg, adapter_factory=factory)
        if endpoint is None:
            # Unknown destinations use cloud policy in preview and cannot reach an SDK.
            with pytest.raises(ValueError, match="missing a base URL"):
                pool.get(LLMScenario.CORE)
            factory.assert_not_called()
        else:
            assert pool.get(LLMScenario.CORE).base_url == endpoint
        response = _public_config_client().post("/api/config/privacy-filter/test", json={
            "sample_text": "ordinary text", "privacy_filter": {"enabled": True},
        })
        assert response.status_code == 200
        assert response.json()["data"]["cloud_egress_outcome"] == expected
        assert response.json()["data"]["chat_llm_is_local"] is (expected == "local_chat_model")

    def test_dry_run_lists_recipient_boundaries_without_provider_details(self, monkeypatch) -> None:
        from magi.config.models import AppConfig

        cfg = AppConfig.model_validate({
            "llm": {
                "selections": {
                    "core": {"provider_id": "test", "model": "test-model"},
                    "embedding": {"provider_id": "test", "model": "test-embedding"},
                },
                "providers": {"test": {
                    "provider_type": "openai", "api_key": "private-test-key",
                    "services": {
                        "chat": {"enabled": True, "base_url": "http://127.0.0.1:11434/v1"},
                        "embedding": {"enabled": True, "base_url": "https://cloud.example/v1"},
                    },
                }},
            },
            "agent": {"memory": {"embedding": {"mode": "remote"}}},
        })
        monkeypatch.setattr(config_module, "get_config", lambda: cfg)
        monkeypatch.setattr("magi.memory.privacy_filter.get_config", lambda: cfg)
        response = _public_config_client().post("/api/config/privacy-filter/test", json={
            "sample_text": "ordinary text", "privacy_filter": {"enabled": True},
        })
        assert response.status_code == 200
        assert response.json()["data"]["recipients"] == {
            "core": "local_endpoint", "auxiliary": "local_endpoint",
            "memory_summarizer": "local_endpoint", "embedding": "remote_or_unknown",
            "vector_storage": "service",
        }
        assert "cloud.example" not in response.text
        assert "private-test-key" not in response.text
        assert "127.0.0.1" not in response.text

    def test_omitting_draft_evaluates_saved_rules(self, monkeypatch) -> None:
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: False)
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={"url": "https://docs.python.org/3/", "sample_text": "Read Python asyncio docs"},
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["evaluated_rules"] == "saved"
        assert data["action"] == "allow"
        assert data["cloud_egress_outcome"] == "sent_unchanged"
        assert data["was_redacted"] is False

    def test_restore_defaults_and_explicit_empty_patterns_persist(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("MAGI_HOME", str(tmp_path))
        monkeypatch.setattr(config_module, "is_active_chat_llm_local", lambda: False)
        reload_config()
        try:
            # Customize to empty lists and verify explicit empty lists persist on reload.
            assert save_config({
                "agent.memory.privacy_filter.blocked_domain_patterns": [],
                "agent.memory.privacy_filter.blocked_path_patterns": [],
            })
            reload_config()
            assert get_config().agent.memory.privacy_filter.blocked_domain_patterns == []
            assert get_config().agent.memory.privacy_filter.blocked_path_patterns == []

            # Restore factory defaults from /security-status and verify saved dry-run matches a default rule.
            client = _public_config_client()
            status_data = client.get("/api/config/security-status").json()["data"]
            assert save_config({
                "agent.memory.privacy_filter.blocked_domain_patterns": status_data["default_blocked_domain_patterns"],
                "agent.memory.privacy_filter.blocked_path_patterns": status_data["default_blocked_path_patterns"],
            })
            reload_config()
            assert get_config().agent.memory.privacy_filter.blocked_domain_patterns == list(
                DEFAULT_PRIVACY_BLOCKED_DOMAIN_PATTERNS
            )
            dry_run = client.post(
                "/api/config/privacy-filter/test",
                json={"path": "/Users/alice/.ssh/id_ed25519"},
            ).json()["data"]
            assert dry_run["evaluated_rules"] == "saved"
            assert dry_run["action"] == "local_only"
            assert dry_run["cloud_egress_outcome"] == "blocked_local_only"
        finally:
            monkeypatch.delenv("MAGI_HOME", raising=False)
            reload_config()
