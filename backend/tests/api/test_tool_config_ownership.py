"""Public API coverage for independently owned tool configuration."""

from _shared.capability_tools import dispatch_registered
from pathlib import Path
from unittest.mock import AsyncMock
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers import config as config_routes
from magi.api.routers import tools as tool_routes
from magi.api.routers.config_schemas import FullPersonalityConfigModel
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.config import loader as config_loader


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    monkeypatch.setattr(config_loader, "get_magi_home", lambda: tmp_path)
    monkeypatch.setattr(config_loader, "_loader", None)
    monkeypatch.setattr(config_routes, "_load_full_personality", FullPersonalityConfigModel)
    monkeypatch.setattr(config_routes, "_refresh_or_initialize_runtime_after_config_update", AsyncMock())
    monkeypatch.setattr(config_routes, "_enqueue_runtime_channels_refresh_command", AsyncMock())
    monkeypatch.setattr(tool_routes, "_ensure_plugins_loaded", lambda: None)
    app = FastAPI()
    app.include_router(
        _build_public_router(config_routes.config_router, _PUBLIC_ROUTE_METHODS["config"]),
        prefix="/api/config",
    )
    app.include_router(
        _build_public_router(tool_routes.tools_router, _PUBLIC_ROUTE_METHODS["tools"]),
        prefix="/api/tools",
    )
    return TestClient(app)


def test_tool_save_survives_later_general_settings_save(client: TestClient) -> None:
    initial = client.get("/api/config/")
    assert initial.status_code == 200
    stale_general_config = initial.json()["data"]
    assert "tools" not in stale_general_config

    tool_changes = {
        "web-search": {
            "enabled": False,
            "updates": {"default_provider": "tavily", "providers.tavily.api_key": "test-search-key"},
        },
        "weather": {"enabled": False, "updates": {"default_provider": "qweather"}},
        "web-fetch": {
            "enabled": False,
            "updates": {
                "allow_rfc2544_benchmark_range": False,
                "allow_private_network": True,
                "private_network_allowlist": ["trusted.example"],
            },
        },
    }
    for name, change in tool_changes.items():
        response = client.put(f"/api/tools/{name}/config", json={**change, "revision": client.get(f"/api/tools/{name}/config").json()["revision"]})
        assert response.status_code == 200
        assert len(response.json()["revision"]) == 64

    stale_general_config["preferences"]["conversation_rhythm_enabled"] = False
    stale_general_config["skills"] = ["selected-skill"]
    saved = client.put("/api/config/", json=stale_general_config)
    assert saved.status_code == 200
    assert saved.json()["data"]["preferences"]["conversation_rhythm_enabled"] is False
    assert "tools" not in saved.json()["data"]

    listed = client.get("/api/tools/config")
    assert listed.status_code == 200
    tools = {item["name"]: item for item in listed.json()["tools"]}
    for name in tool_changes:
        assert tools[name]["enabled"] is False
    assert tools["web-search"]["current_values"]["default_provider"] == "tavily"
    assert "providers.tavily.api_key" not in tools["web-search"]["current_values"]
    assert tools["weather"]["current_values"]["default_provider"] == "qweather"
    assert tools["web-fetch"]["current_values"] == tool_changes["web-fetch"]["updates"]

    raw_config_text = config_loader.get_config_file_path().read_text()
    stored = yaml.safe_load(raw_config_text)
    assert "builtIn" not in stored["tools"]
    assert stored["tools"]["skills"] == ["selected-skill"]
    assert stored["tools"]["web_search"]["enabled"] is False
    assert stored["tools"]["web_search"]["providers"]["tavily"]["api_key"].startswith("secret_ref:agent:")
    assert "test-search-key" not in raw_config_text
    assert config_loader.get_config().tools.web_search.providers["tavily"].api_key == "test-search-key"
    assert stored["tools"]["web_fetch"]["allow_rfc2544_benchmark_range"] is False


def test_fake_ip_policy_update_does_not_enable_private_access(client: TestClient) -> None:
    initial = client.get("/api/tools/web-fetch/config")
    assert initial.status_code == 200
    assert initial.json()["config_specs"] == []
    assert initial.json()["current_values"]["allow_rfc2544_benchmark_range"] is True

    for enabled in (False, True):
        response = client.put(
            "/api/tools/web-fetch/config",
            json={
                "revision": client.get("/api/tools/web-fetch/config").json()["revision"],
                "updates": {"allow_rfc2544_benchmark_range": enabled},
            },
        )
        assert response.status_code == 200
        assert len(response.json()["revision"]) == 64
        current = client.get("/api/tools/web-fetch/config").json()
        assert current["enabled"] is True
        assert current["current_values"] == {
            "allow_rfc2544_benchmark_range": enabled,
            "allow_private_network": False,
            "private_network_allowlist": [],
        }


def test_failed_tool_save_is_an_http_error(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("magi.config.save_config", lambda updates: False)
    response = client.put(
        "/api/tools/web-fetch/config",
        json={"revision": client.get("/api/tools/web-fetch/config").json()["revision"], "updates": {"allow_rfc2544_benchmark_range": True}},
    )
    assert response.status_code == 500


def test_tools_only_offer_settings_with_a_persisted_namespace(client: TestClient) -> None:
    supported = client.get("/api/tools/weather/config").json()
    assert supported["configurable"] is True
    unsupported = client.get("/api/tools/file_read/config").json()
    assert unsupported["configurable"] is False
    rejected = client.put("/api/tools/file_read/config", json={
        "revision": unsupported["revision"], "updates": {}, "enabled": False,
    })
    assert rejected.status_code == 422


def test_tool_revision_covers_secrets_and_is_scoped_to_one_tool(client: TestClient) -> None:
    search = client.get("/api/tools/web-search/config").json()
    weather = client.get("/api/tools/weather/config").json()
    assert client.put("/api/tools/web-search/config", json={"updates": {}, "enabled": False}).status_code == 428
    saved = client.put("/api/tools/web-search/config", json={"revision": search["revision"], "updates": {"providers.tavily.api_key": "new-private-test-key"}})
    assert saved.status_code == 200
    assert saved.json()["revision"] != search["revision"]
    assert "new-private-test-key" not in saved.text
    rejected = client.put("/api/tools/web-search/config", json={"revision": search["revision"], "updates": {}, "enabled": False})
    assert rejected.status_code == 409
    assert client.get("/api/tools/web-search/config").json()["enabled"] is True
    assert client.put("/api/tools/weather/config", json={"revision": weather["revision"], "updates": {}, "enabled": False}).status_code == 200


def test_simultaneous_tool_edits_have_one_winner(client: TestClient) -> None:
    revision = client.get("/api/tools/web-fetch/config").json()["revision"]
    barrier = Barrier(2)

    def submit(host: str) -> int:
        barrier.wait(timeout=5)
        return client.put("/api/tools/web-fetch/config", json={"revision": revision, "updates": {"private_network_allowlist": [host]}}).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(submit, host) for host in ("first.example", "second.example")]
        assert sorted(future.result(timeout=10) for future in futures) == [200, 409]

def test_public_tool_schema_exposes_only_applicable_provider_settings(client, monkeypatch):
    from magi.tools.registry import ToolRegistry
    from magi.tools.builtin.powershell_tool import PowerShellTool

    registry = ToolRegistry()
    registry.register(PowerShellTool)
    monkeypatch.setattr("magi.tools.registry.tool_registry", registry)
    shell = client.get("/api/tools/powershell/config")
    assert shell.status_code == 200
    assert shell.json()["display_name"] == "PowerShell"
    response = client.get("/api/tools/web-search/config")
    assert response.status_code == 200
    specs = {spec["path"]: spec for spec in response.json()["config_specs"]}
    assert specs["default_provider"]["enum"] == [
        "duckduckgo",
        "brave",
        "perplexity",
        "searxng",
        "tavily",
    ]
    assert specs["providers.{provider}.api_key"]["providers"] == ["brave", "perplexity", "tavily"]
    assert specs["providers.{provider}.base_url"]["providers"] == ["duckduckgo", "searxng"]


@pytest.mark.parametrize("provider", ["brave", "perplexity", "tavily"])
def test_provider_secret_is_persisted_but_absent_from_every_public_snapshot(client, provider):
    secret = f"private-{provider}-key"
    path = f"providers.{provider}.api_key"
    before = client.get("/api/tools/web-search/config").json()
    response = client.put(
        "/api/tools/web-search/config",
        json={"revision": before["revision"], "updates": {path: secret}},
    )
    assert response.status_code == 200
    assert response.json()["revision"] != before["revision"]
    reread = client.get("/api/tools/web-search/config")
    listing = client.get("/api/tools/config")
    assert reread.status_code == listing.status_code == 200
    for payload in [response, reread, listing]:
        assert secret not in payload.text
    assert path not in reread.json()["current_values"]
    raw_config_text = config_loader.get_config_file_path().read_text()
    stored = yaml.safe_load(raw_config_text)
    assert stored["tools"]["web_search"]["providers"][provider]["api_key"].startswith("secret_ref:agent:")
    assert secret not in raw_config_text
    assert config_loader.get_config().tools.web_search.providers[provider].api_key == secret


def test_empty_tool_update_returns_identical_snapshot_without_writing_or_reloading(
    client, monkeypatch
):
    from unittest.mock import Mock
    import magi.config as config

    before = client.get("/api/tools/web-search/config")
    assert before.status_code == 200
    save, reload = Mock(), Mock()
    monkeypatch.setattr(config, "save_config", save)
    monkeypatch.setattr(config, "reload_config", reload)
    response = client.put(
        "/api/tools/web-search/config", json={"revision": before.json()["revision"], "updates": {}}
    )
    assert response.status_code == 200
    assert response.json() == before.json()
    save.assert_not_called()
    reload.assert_not_called()


@pytest.mark.parametrize("name", ["bash", "powershell"])
def test_native_shell_opt_in_controls_live_export_and_dispatch(client, monkeypatch, name):
    import asyncio
    from magi.agent.execution.function_calling.tools import build_tools_parameter
    from magi.tools.registry import ToolRegistry
    from magi.tools.builtin.bash_tool import BashTool
    from magi.tools.builtin.powershell_tool import PowerShellTool
    from magi.core.tool_context import ToolExecutionContext
    from magi_plugin_sdk.tools import ToolResult

    registry = ToolRegistry()
    registry.register(BashTool if name == "bash" else PowerShellTool)
    shell = registry.get_tool(name)
    execute = AsyncMock(return_value=ToolResult(success=True, data={}))
    monkeypatch.setattr(shell, "execute", execute)
    monkeypatch.setattr("magi.tools.registry.tool_registry", registry)
    endpoint = f"/api/tools/{name}/config"
    initial = client.get(endpoint).json()
    assert initial["configurable"] and not initial["enabled"]
    context = ToolExecutionContext(agent_id="user", permissions=["dangerous_tools"])

    def attempt():
        return asyncio.run(dispatch_registered(registry, name, {"command": "echo test"}, context))

    assert name not in registry.list_tools()
    assert not build_tools_parameter(registry, [name])
    assert not attempt().success
    execute.assert_not_awaited()
    enabled = client.put(endpoint, json={"revision": initial["revision"], "updates": {}, "enabled": True})
    assert enabled.status_code == 200 and enabled.json()["enabled"]
    assert enabled.json()["revision"] != initial["revision"]
    assert name in registry.list_tools()
    assert build_tools_parameter(registry, [name])[0]["function"]["name"] == name
    assert attempt().success
    disabled = client.put(endpoint, json={"revision": enabled.json()["revision"], "updates": {}, "enabled": False})
    assert not disabled.json()["enabled"] and not attempt().success
    execute.assert_awaited_once()


@pytest.mark.parametrize(("name", "updates"), [
    ("web-fetch", {"default_provider": "curl"}),
    ("web-fetch", {"providers.http.base_url": "unused"}),
    ("web-fetch", {"allow_private_network": "true"}),
    ("web-search", {"providers.duckduckgo.api_key": "unused"}),
    ("web-search", {"default_provider": "not-installed"}),
    ("web-search", {"providers.searxng.base_url": "https://login:pass@search.example"}),
    ("web-search", {"providers.duckduckgo.base_url": "https://search.example/?key=secret"}),
    ("weather", {"providers.qweather.base_url": "example.com:invalid"}),
    ("weather", {"providers.qweather.extra.api_key": "unused"}),
    ("weather", {"providers.openmeteo.api_key": "unused"}),
])
def test_unpublished_tool_fields_fail_without_partial_enablement(client, name, updates):
    route = f"/api/tools/{name}/config"
    before = client.get(route).json()
    response = client.put(route, json={"revision": before["revision"], "updates": updates, "enabled": False})
    assert response.status_code == 422
    assert client.get(route).json() == before
