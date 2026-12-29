"""REST API tests for the MCP router.

Mounts the filtered public router on a fresh FastAPI app and uses a stub
MCPConnection so tests don't depend on real subprocess MCP servers.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routers.mcp import mcp_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.mcp.config import MCPServerConfig
from magi.mcp import lifecycle as mcp_lifecycle
from magi.mcp.connection import ConnectionState, MCPConnection
from magi.mcp.manager import MCPManager
from magi.mcp.protocol import JsonRpcRequest, JsonRpcResponse
from magi.tools.registry import ToolRegistry
from magi.utils.runtime import set_runtime_dir
from magi.utils import runtime as rt_mod


class _StubConn(MCPConnection):
    """Minimal in-memory MCPConnection that auto-replies to standard MCP RPCs."""

    def __init__(self, tools=None, resources=None):
        super().__init__()
        self._tools = tools or []
        self._resources = resources or []

    async def _start_transport(self):
        self.state = ConnectionState.CONNECTED

    async def _stop_transport(self):
        self.state = ConnectionState.DISCONNECTED

    async def _send_raw(self, msg):
        if not isinstance(msg, JsonRpcRequest):
            return
        if msg.method == "initialize":
            await self._dispatch(JsonRpcResponse(
                id=msg.id,
                result={
                    "protocolVersion": "2025-11-25",
                    "capabilities": {"tools": {}, "resources": {}},
                },
            ))
        elif msg.method == "tools/list":
            await self._dispatch(JsonRpcResponse(id=msg.id, result={"tools": self._tools}))
        elif msg.method == "resources/list":
            await self._dispatch(JsonRpcResponse(id=msg.id, result={"resources": self._resources}))
        elif msg.method == "resources/templates/list":
            await self._dispatch(JsonRpcResponse(id=msg.id, result={"resourceTemplates": []}))
        elif msg.method == "resources/read":
            await self._dispatch(
                JsonRpcResponse(
                    id=msg.id,
                    result={
                        "contents": [
                            {
                                "uri": (msg.params or {}).get("uri"),
                                "mimeType": "text/plain",
                                "text": "hello",
                            }
                        ]
                    },
                )
            )


@pytest.fixture
def client(tmp_path, monkeypatch):
    set_runtime_dir(tmp_path)
    registry = ToolRegistry()

    def _factory(_cfg):
        return _StubConn(
            tools=[
                {
                    "name": "echo",
                    "description": "",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ],
            resources=[
                {"uri": "file:///x.txt", "name": "x", "mimeType": "text/plain"}
            ],
        )

    manager = MCPManager(registry=registry, connection_factory=_factory)
    monkeypatch.setattr(mcp_lifecycle, "_active_manager", manager)

    app = FastAPI()
    app.include_router(
        _build_public_router(mcp_router, _PUBLIC_ROUTE_METHODS["mcp"]),
        prefix="/api/mcp",
    )
    with TestClient(app) as test_client:
        yield test_client, manager
        test_client.portal.call(manager.stop_all)

    monkeypatch.setattr(mcp_lifecycle, "_active_manager", None)
    rt_mod._runtime_paths = None


def test_updates_require_original_unmasked_configuration_revision(client):
    c, _ = client
    original = {"server": {"id": "cas", "name": "Original"},
                "transport": {"kind": "http", "url": "https://example.test/mcp",
                              "headers": {"Authorization": "first-secret"}}}
    created = c.post("/api/mcp/servers", json=original).json()
    assert "first-secret" not in str(created)
    assert c.patch("/api/mcp/servers/cas", json=original).status_code == 428
    replacement = {**original, "expected_revision": created["revision"],
                   "transport": {**original["transport"], "headers": {"Authorization": "second-secret"}}}
    accepted = c.patch("/api/mcp/servers/cas", json=replacement)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["revision"] != created["revision"]
    assert c.patch("/api/mcp/servers/cas", json={**original, "expected_revision": created["revision"]}).status_code == 409
    assert c.get("/api/mcp/servers").json()["data"][0]["revision"] == accepted.json()["revision"]


@pytest.mark.asyncio
async def test_concurrent_updates_hold_revision_across_process_restart(client, monkeypatch):
    import asyncio
    import httpx

    c, mgr = client
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=c.app), base_url="http://test") as http:
        body = {"server": {"id": "race", "name": "Original", "autostart": True},
                "transport": {"kind": "stdio", "command": "x"}}
        first = (await http.post("/api/mcp/servers", json=body)).json()
        entered, release = asyncio.Event(), asyncio.Event()
        original_stop = mgr.stop_server_in_operation

        async def delayed_stop(server_id):
            entered.set()
            await release.wait()
            await original_stop(server_id)

        monkeypatch.setattr(mgr, "stop_server_in_operation", delayed_stop)
        update = {**body, "expected_revision": first["revision"],
                  "server": {**body["server"], "name": "Winner"}}
        winner = asyncio.create_task(http.patch("/api/mcp/servers/race", json=update))
        await asyncio.wait_for(entered.wait(), timeout=2)
        loser = asyncio.create_task(http.patch("/api/mcp/servers/race", json={**update, "server": {**body["server"], "name": "Stale"}}))
        await asyncio.sleep(0)
        assert not loser.done()
        release.set()
        accepted, conflict = await asyncio.wait_for(asyncio.gather(winner, loser), timeout=2)
        assert accepted.status_code == 200, accepted.text
        assert conflict.status_code == 409, conflict.text
        assert mgr.list_configs()[0].server.name == "Winner"
        await mgr.stop_all()


def test_create_then_list_then_delete_server(client, tmp_path):
    c, mgr = client
    initial = c.get("/api/mcp/servers")
    assert initial.status_code == 200
    assert initial.json() == {"data": []}
    body = {
        "server": {"id": "demo", "name": "Demo", "autostart": True},
        "transport": {"kind": "stdio", "command": "x"},
    }
    r = c.post("/api/mcp/servers", json=body)
    assert r.status_code == 201, r.text
    payload = r.json()
    assert payload["id"] == "demo"
    assert payload["state"] == "connected"
    assert payload["tool_count"] == 1
    assert payload["tools"] == {"include": None}
    assert payload["available_tools"] == [
        {
            "name": "echo",
            "description": "",
            "enabled": True,
            "available": True,
        }
    ]
    assert payload["resource_count"] == 1

    cfg_path = tmp_path / "config" / "mcp" / "demo.toml"
    assert cfg_path.exists()
    body_text = cfg_path.read_text()
    assert 'id = "demo"' in body_text
    assert "autostart = true" in body_text
    # And the file must be loadable round-trip
    from magi.mcp.loader import MCPConfigLoader

    cfgs = MCPConfigLoader(cfg_path.parent).load_all()
    assert cfgs[0].server.autostart is True

    r = c.get("/api/mcp/servers")
    assert len(r.json()["data"]) == 1

    before = r.json()
    duplicate = c.post(
        "/api/mcp/servers",
        json={
            **body,
            "server": {**body["server"], "name": "Conflict"},
            "transport": {"kind": "stdio", "command": "changed"},
        },
    )
    assert duplicate.status_code == 409
    assert c.get("/api/mcp/servers").json() == before
    assert cfg_path.read_text() == body_text

    r = c.delete("/api/mcp/servers/demo")
    assert r.status_code == 204
    assert not cfg_path.exists()
    assert mgr.is_running("demo") is False
    assert c.get("/api/mcp/servers").json() == {"data": []}


def test_explicit_tool_include_controls_registration_and_round_trips(client, tmp_path):
    c, mgr = client
    body = {
        "server": {"id": "demo", "name": "Demo", "autostart": True},
        "transport": {"kind": "stdio", "command": "x"},
        "tools": {"include": []},
        "tool_overrides": {"echo": {"risk": "medium"}},
    }

    response = c.post("/api/mcp/servers", json=body)

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["tool_count"] == 0
    assert payload["tools"] == {"include": []}
    assert payload["available_tools"][0]["name"] == "echo"
    assert payload["available_tools"][0]["enabled"] is False
    assert payload["tool_overrides"] == {"echo": {"risk": "medium"}}
    assert mgr._registry.get_tool("mcp__demo__echo") is None  # type: ignore[attr-defined]

    cfg_path = tmp_path / "config" / "mcp" / "demo.toml"
    config_text = cfg_path.read_text()
    assert "[tools]" in config_text
    assert "include = []" in config_text

    from magi.mcp.loader import MCPConfigLoader

    [loaded] = MCPConfigLoader(cfg_path.parent).load_all()
    assert loaded.tools.include == []
    assert loaded.tool_overrides["echo"].risk == "medium"


@pytest.mark.parametrize(
    "transport",
    [
        {"kind": "stdio", "command": "echo", "env": {"demo.token": "synthetic-secret"}},
        {
            "kind": "http",
            "url": "https://example.com/mcp",
            "headers": {"X.Custom.Token": "synthetic-secret"},
        },
    ],
    ids=["stdio-env", "http-headers"],
)
def test_create_and_update_preserve_toml_keys_and_risk_overrides(client, tmp_path, transport):
    from magi.mcp.loader import MCPConfigLoader

    c, _ = client
    body = {
        "server": {
            "id": "quoted-keys",
            "name": 'Demo "server"',
            "description": "Line one\nLine two\tC:\\mcp",
        },
        "transport": transport,
        "tools": {"include": []},
        "tool_overrides": {
            "search.web": {"risk": "high"},
            'lookup"item': {"risk": "medium"},
            "查找文档": {"risk": "low", "effect": "read_only"},
        },
    }
    loader = MCPConfigLoader(tmp_path / "config" / "mcp")

    created = c.post("/api/mcp/servers", json=body)

    assert created.status_code == 201, created.text
    [loaded] = loader.load_all()
    assert loaded == MCPServerConfig.model_validate({k: v for k, v in body.items() if k != "expected_revision"})

    body["server"]["name"] = "Updated server"
    body["tool_overrides"]["search.web"]["risk"] = "destructive"
    body["tools"]["include"] = ["search.web"]
    body["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "quoted-keys")
    updated = c.patch("/api/mcp/servers/quoted-keys", json=body)

    assert updated.status_code == 200, updated.text
    [loaded] = loader.load_all()
    assert loaded == MCPServerConfig.model_validate({k: v for k, v in body.items() if k != "expected_revision"})


def test_start_and_stop_endpoints(client):
    c, mgr = client
    body = {
        "server": {"id": "demo", "name": "Demo"},  # autostart default false
        "transport": {"kind": "stdio", "command": "x"},
    }
    r = c.post("/api/mcp/servers", json=body)
    assert r.status_code == 201
    assert r.json()["state"] == "disconnected"

    r = c.post("/api/mcp/servers/demo/start")
    assert r.status_code == 200
    assert r.json()["state"] == "connected"
    assert mgr.is_running("demo")

    r = c.post("/api/mcp/servers/demo/stop")
    assert r.status_code == 200
    assert r.json()["state"] == "disconnected"
    assert not mgr.is_running("demo")
    logs = c.get("/api/mcp/servers/demo/logs")
    assert logs.status_code == 200
    assert logs.json() == {"server_id": "demo", "stderr": [], "last_error": None}


def test_resources_listed_and_read(client):
    c, _ = client
    body = {
        "server": {"id": "demo", "name": "Demo", "autostart": True},
        "transport": {"kind": "stdio", "command": "x"},
    }
    c.post("/api/mcp/servers", json=body)

    r = c.get("/api/mcp/resources")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data == [
        {
            "server_id": "demo",
            "uri": "file:///x.txt",
            "name": "x",
            "mimeType": "text/plain",
        }
    ]

    r = c.post(
        "/api/mcp/resources/read",
        json={"server_id": "demo", "uri": "file:///x.txt"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["contents"][0]["text"] == "hello"


def test_resource_read_requires_running_server(client):
    c, _ = client
    body = {
        "server": {"id": "demo", "name": "Demo"},
        "transport": {"kind": "stdio", "command": "x"},
    }
    c.post("/api/mcp/servers", json=body)
    r = c.post(
        "/api/mcp/resources/read",
        json={"server_id": "demo", "uri": "file:///x.txt"},
    )
    assert r.status_code == 400


def test_mcp_status_and_logs_redact_arbitrary_configured_values(client):
    c, mgr = client
    secret = "mcp-router-custom-secret"
    body = {
        "server": {"id": "demo", "name": "Demo", "autostart": True},
        "transport": {
            "kind": "stdio",
            "command": "x",
            "env": {"UNUSUAL_SETTING": secret},
        },
    }
    assert c.post("/api/mcp/servers", json=body).status_code == 201
    mgr._runtimes["demo"].last_error = f"failed with {secret}"  # type: ignore[attr-defined]

    status_payload = c.get("/api/mcp/servers").json()["data"][0]
    logs_payload = c.get("/api/mcp/servers/demo/logs").json()

    assert secret not in str(logs_payload)
    assert status_payload["last_error"] == "failed with [REDACTED]"
    assert logs_payload["last_error"] == "failed with [REDACTED]"


def test_patch_updates_and_restarts(client, monkeypatch):
    c, mgr = client
    factory = mgr._factory
    opened = []

    def capture_connection(config):
        connection = factory(config)
        opened.append((config.model_dump(), connection))
        return connection

    monkeypatch.setattr(mgr, "_factory", capture_connection)
    body = {
        "server": {"id": "demo", "name": "Demo", "autostart": True},
        "transport": {"kind": "stdio", "command": "x"},
    }
    c.post("/api/mcp/servers", json=body)
    assert mgr.is_running("demo")
    assert len(opened) == 1
    previous_connection = opened[0][1]

    update = {
        "server": {"id": "demo", "name": "Demo Renamed"},
        "transport": {"kind": "stdio", "command": "y", "args": ["--flag"]},
    }
    update["expected_revision"] = next(
        row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "demo"
    )
    r = c.patch("/api/mcp/servers/demo", json=update)
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Demo Renamed"
    assert body["state"] == "connected"
    assert body["transport"]["args"] == ["--flag"]
    assert len(opened) == 2
    config, current_connection = opened[-1]
    assert current_connection is not previous_connection
    assert previous_connection.state is ConnectionState.DISCONNECTED
    assert current_connection.state is ConnectionState.CONNECTED
    assert config["transport"]["command"] == "y"
    assert config["transport"]["args"] == ["--flag"]


def test_http_transport_headers_masked_in_responses(client):
    c, _ = client
    body = {
        "server": {"id": "httpsrv", "name": "HTTP"},
        "transport": {
            "kind": "http",
            "url": "https://example.com/mcp",
            "headers": {
                "Authorization": "Bearer secret-token-123",
                "X-Empty": "",
            },
        },
    }
    r = c.post("/api/mcp/servers", json=body)
    assert r.status_code == 201, r.text
    payload = r.json()
    # Header names visible, values masked.
    assert payload["transport"]["headers"]["Authorization"] == "***"
    # Empty values stay empty.
    assert payload["transport"]["headers"]["X-Empty"] == ""
    # Secret must not appear anywhere in response body.
    assert "secret-token-123" not in r.text

    # Also masked on listing.
    r = c.get("/api/mcp/servers")
    assert r.status_code == 200
    assert "secret-token-123" not in r.text
    listed = r.json()["data"][0]
    assert listed["transport"]["headers"]["Authorization"] == "***"

    # Single-server endpoints (start/stop) also mask.
    r = c.post("/api/mcp/servers/httpsrv/stop")
    assert r.status_code == 200
    assert "secret-token-123" not in r.text
    assert r.json()["transport"]["headers"]["Authorization"] == "***"


def test_patch_preserves_masked_http_header_values(client, tmp_path):
    c, mgr = client
    secret = "secret-token-123"
    create = {
        "server": {"id": "httpsrv", "name": "HTTP"},
        "transport": {
            "kind": "http",
            "url": "https://example.com/mcp",
            "headers": {"Authorization": f"Bearer {secret}"},
        },
    }
    created = c.post("/api/mcp/servers", json=create).json()

    update = {
        "server": {"id": "httpsrv", "name": "HTTP"},
        "transport": created["transport"],
        "runtime": created["runtime"],
        "tools": {"include": []},
    }
    update["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "httpsrv")
    response = c.patch("/api/mcp/servers/httpsrv", json=update)

    assert response.status_code == 200, response.text
    cfg = next(item for item in mgr.list_configs() if item.server.id == "httpsrv")
    assert cfg.transport.headers["Authorization"] == f"Bearer {secret}"
    config_text = (tmp_path / "config" / "mcp" / "httpsrv.toml").read_text()
    assert f"Bearer {secret}" in config_text
    assert 'Authorization = "***"' not in config_text


def test_masked_edit_after_restart_keeps_header_reference(client, tmp_path, monkeypatch):
    from magi.mcp.loader import MCPConfigLoader

    c, mgr = client
    secret = "private-service-token"
    monkeypatch.setenv("MAGI_TEST_SERVICE", secret)
    reference = "Bearer ${env:MAGI_TEST_SERVICE}"
    server = {"id": "header-ref", "name": "Initial", "autostart": False}
    original = c.post("/api/mcp/servers", json={
        "server": server,
        "transport": {"kind": "http", "url": "https://example.test", "headers": {"Authorization": reference}},
    })
    assert original.status_code == 201
    config_dir = tmp_path / "config" / "mcp"
    [from_disk] = MCPConfigLoader(config_dir).load_all()
    mgr.add_config(from_disk)
    response = c.get("/api/mcp/servers")
    [reloaded] = response.json()["data"]
    assert reloaded["transport"]["headers"] == {"Authorization": "***"}
    edited = c.patch("/api/mcp/servers/header-ref", json={
        "expected_revision": reloaded["revision"],
        "server": {**server, "name": "Revised"},
        "transport": reloaded["transport"],
    })
    assert edited.status_code == 200
    persisted = (config_dir / "header-ref.toml").read_text()
    assert reference in persisted
    assert secret not in persisted + original.text + response.text + edited.text


def test_stdio_transport_credentials_are_write_only(client, tmp_path):
    c, mgr = client
    secrets = {
        "env": "stdio-env-secret",
        "mode": "stdio-mode-value",
        "arg": "stdio-arg-secret",
        "url_user": "stdio-user",
        "url_password": "stdio-password",
        "url_token": "stdio-url-token",
    }
    body = {
        "server": {"id": "stdio-secrets", "name": "Stdio secrets"},
        "transport": {
            "kind": "stdio",
            "command": "example-mcp",
            "args": [
                "--api-key",
                secrets["arg"],
                (
                    "--endpoint=https://"
                    f"{secrets['url_user']}:{secrets['url_password']}@example.com/mcp"
                    f"?token={secrets['url_token']}&mode=read"
                ),
            ],
            "env": {"ACCESS_TOKEN": secrets["env"], "MODE": secrets["mode"]},
        },
    }

    response = c.post("/api/mcp/servers", json=body)

    assert response.status_code == 201, response.text
    transport = response.json()["transport"]
    assert transport["args"] == [
        "--api-key",
        "***",
        "--endpoint=https://***:***@example.com/mcp?token=***&mode=read",
    ]
    assert transport["env"] == {"ACCESS_TOKEN": "***", "MODE": "***"}
    assert all(secret not in response.text for secret in secrets.values())

    round_trip = {
        "server": {"id": "stdio-secrets", "name": "Stdio secrets"},
        "transport": transport,
        "runtime": response.json()["runtime"],
    }
    round_trip["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "stdio-secrets")
    updated = c.patch("/api/mcp/servers/stdio-secrets", json=round_trip)
    assert updated.status_code == 200, updated.text
    config = next(item for item in mgr.list_configs() if item.server.id == "stdio-secrets")
    assert config.transport.args == body["transport"]["args"]
    assert config.transport.env == body["transport"]["env"]
    config_text = (tmp_path / "config" / "mcp" / "stdio-secrets.toml").read_text()
    assert secrets["arg"] in config_text
    assert secrets["env"] in config_text

    changed_target = {
        **round_trip,
        "transport": {**transport, "command": "different-mcp"},
    }
    changed_target["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "stdio-secrets")
    rejected = c.patch("/api/mcp/servers/stdio-secrets", json=changed_target)
    assert rejected.status_code == 400
    assert "must be re-entered" in rejected.text

    changed_directory = {
        **changed_target,
        "transport": {**transport, "cwd": "/another/working/directory"},
    }
    rejected = c.patch("/api/mcp/servers/stdio-secrets", json=changed_directory)
    assert rejected.status_code == 400
    assert config.transport.cwd == ""
    assert all(secret not in rejected.text for secret in secrets.values())

    replacement = {
        **round_trip,
        "transport": {
            "kind": "stdio",
            "command": "different-mcp",
            "args": ["--api-key", "new-arg-secret"],
            "cwd": "",
            "env": {"ACCESS_TOKEN": "new-env-secret", "MODE": "new-mode"},
        },
    }
    replacement["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "stdio-secrets")
    replaced = c.patch("/api/mcp/servers/stdio-secrets", json=replacement)
    assert replaced.status_code == 200, replaced.text
    assert "new-arg-secret" not in replaced.text
    assert "new-env-secret" not in replaced.text


def test_http_url_credentials_are_write_only_and_origin_bound(client, tmp_path):
    c, mgr = client
    body = {
        "server": {"id": "http-url-secrets", "name": "HTTP URL secrets"},
        "transport": {
            "kind": "http",
            "url": (
                "https://url-user:url-password@example.com/mcp"
                "?access_token=url-token&mode=read"
            ),
            "headers": {"Authorization": "Bearer header-secret"},
        },
    }

    response = c.post("/api/mcp/servers", json=body)

    assert response.status_code == 201, response.text
    transport = response.json()["transport"]
    assert transport["url"] == (
        "https://***:***@example.com/mcp?access_token=***&mode=read"
    )
    assert transport["headers"] == {"Authorization": "***"}
    for secret in ("url-user", "url-password", "url-token", "header-secret"):
        assert secret not in response.text

    round_trip = {
        "server": {"id": "http-url-secrets", "name": "HTTP URL secrets"},
        "transport": transport,
        "runtime": response.json()["runtime"],
    }
    round_trip["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "http-url-secrets")
    updated = c.patch("/api/mcp/servers/http-url-secrets", json=round_trip)
    assert updated.status_code == 200, updated.text
    config = next(item for item in mgr.list_configs() if item.server.id == "http-url-secrets")
    assert config.transport.url == body["transport"]["url"]
    assert config.transport.headers == body["transport"]["headers"]
    config_text = (tmp_path / "config" / "mcp" / "http-url-secrets.toml").read_text()
    assert "url-password" in config_text
    assert "header-secret" in config_text

    changed_origin = {
        **round_trip,
        "transport": {
            "kind": "http",
            "url": "https://other.example/mcp",
            "headers": {"Authorization": "***"},
        },
    }
    changed_origin["expected_revision"] = next(row["revision"] for row in c.get("/api/mcp/servers").json()["data"] if row["id"] == "http-url-secrets")
    rejected = c.patch("/api/mcp/servers/http-url-secrets", json=changed_origin)
    assert rejected.status_code == 400
    assert "must be re-entered" in rejected.text


def test_create_rejects_masked_mcp_credentials_without_stored_values(client):
    c, _ = client
    response = c.post(
        "/api/mcp/servers",
        json={
            "server": {"id": "masked-create", "name": "Masked create"},
            "transport": {
                "kind": "http",
                "url": "https://example.com/mcp",
                "headers": {"Authorization": "***"},
            },
        },
    )

    assert response.status_code == 400


@pytest.mark.parametrize(
    "method,suffix", [("POST", "/start"), ("POST", "/stop"), ("DELETE", ""), ("PATCH", "")]
)
def test_unknown_server_mutations_return_404_without_creating_configuration(client, method, suffix):
    c, manager = client
    body = {"server": {"id": "nope", "name": "x"}, "transport": {"kind": "stdio", "command": "x"}}
    response = c.request(
        method, "/api/mcp/servers/nope" + suffix, **({"json": body} if method == "PATCH" else {})
    )
    assert response.status_code == 404
    assert manager.list_configs() == []
    assert c.get("/api/mcp/servers").json() == {"data": []}
