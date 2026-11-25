"""Tests for config security-status and privacy-filter dry-run endpoints."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers import config as config_module
from magi.api.routers.config import config_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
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
        assert len(data["default_blocked_domain_patterns"]) > 0
        assert len(data["default_blocked_path_patterns"]) > 0

    def test_privacy_filter_dry_run_matches_domain_and_supports_draft_drop_override(self) -> None:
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

    def test_privacy_filter_dry_run_matches_path_and_redacts_cloud_secrets(self) -> None:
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
        assert data["was_redacted"] is True
        assert "sk-live-1234567890abcdef" not in data["redacted_text"]

    def test_privacy_filter_dry_run_allows_normal_input(self) -> None:
        client = _public_config_client()
        response = client.post(
            "/api/config/privacy-filter/test",
            json={
                "url": "https://docs.python.org/3/",
                "sample_text": "Read Python asyncio docs",
                "privacy_filter": {
                    "enabled": True,
                    "default_action": "local_only",
                    "blocked_domain_patterns": ["*.bank"],
                    "blocked_path_patterns": ["*.env"],
                    "redact_cloud_egress": True,
                },
            },
        )
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["action"] == "allow"
        assert data["matched_rule"] is None
        assert data["was_redacted"] is False
