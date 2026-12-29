"""Tests for the /api/commands router."""

from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from magi_plugin_sdk.tools import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

from magi.api.routers.commands import commands_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.commands.resolver import UserInvocableResolver
from magi.commands import resolver as resolver_mod
from magi.control.permission.contracts import PermissionDecision, PermissionOutcome


class _EchoTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(
            name="echo",
            effect_class="read_only", effect_replay_policy="read_only",
            description="Echo input",
            category="test",
            parameters=[
                ToolParameter(
                    name="text", type=ParameterType.STRING, description="", required=True
                ),
            ],
            metadata={"user_invocable": True},
        )

    async def execute(self, parameters, context):
        return ToolResult(success=True, data={"output": parameters["text"]})


@pytest.fixture
async def client(monkeypatch, tmp_path, runtime_paths_with_schema):
    # Keep production assembly and chat state while replacing the tool adapter.
    echo = _EchoTool()
    registry = MagicMock()
    registry.resolve_tool_name.side_effect = lambda name: name
    registry.get_tool.side_effect = lambda name: echo if name == "echo" else None
    registry.list_tools.return_value = ["echo"]
    registry.get_tool_info.side_effect = lambda name: (
        echo.get_info() if name == "echo" else None
    )

    async def _execute(name, args, ctx):
        if name == "echo":
            return await echo.execute(args, ctx)
        raise KeyError(name)

    registry.execute = _execute

    from magi.api.routers import commands as commands_module
    monkeypatch.setattr("magi.tools.registry.tool_registry", registry)

    # Force a clean resolver pinned at a tmp whitelist.
    monkeypatch.setattr(resolver_mod, "_default_resolver", UserInvocableResolver(
        whitelist_path=tmp_path / "missing.toml",
    ))

    from _shared.command_chat import open_command_store

    store = await open_command_store(runtime_paths_with_schema, user_id="local_user", session_id="s1")
    from magi.bootstrap.api_dependencies import build_api_runtime_dependencies
    from magi.bootstrap.context import RuntimeBootstrapContext

    context = RuntimeBootstrapContext()
    context.chat.store = store
    monkeypatch.setattr(commands_module, "get_api_runtime_dependencies", lambda: build_api_runtime_dependencies(context))
    monkeypatch.setattr(
        "magi.chat.provider.get_chat_message_notifier",
        lambda: SimpleNamespace(broadcast_chat_message_upsert=AsyncMock()),
    )

    class _AllowingGateway:
        async def gate(self, **kwargs):  # type: ignore[no-untyped-def]
            _ = kwargs
            return PermissionDecision(
                request_id="req_allow",
                outcome=PermissionOutcome.ALLOWED,
                source="test",
                reason="ok",
            )

    monkeypatch.setattr(
        "magi.control.permission.provider.get_permission_gateway",
        lambda: _AllowingGateway(),
    )

    app = FastAPI()
    app.include_router(_build_public_router(commands_router, _PUBLIC_ROUTE_METHODS["commands"]), prefix="/api/commands")
    with TestClient(app) as test_client:
        yield test_client, store
    await store.shutdown()


def test_list_user_invocable_commands(client):
    c, _ = client
    r = c.get("/api/commands/")
    assert r.status_code == 200
    payload = r.json()
    echo = next(item for item in payload["data"] if item["name"] == "echo")
    assert echo["kind"] == "tool"
    assert echo["execution_owner"] == "command_runner"
    assert echo["description"] == "Echo input"
    assert {item["name"] for item in payload["data"]} >= {
        "auto",
        "fast",
        "deep",
        "clear",
    }
    cancel = next(item for item in payload["data"] if item["name"] == "cancel")
    assert cancel["visibility"] == "composer"
    fast = next(item for item in payload["data"] if item["name"] == "fast")
    assert fast["visibility"] == "composer"
    assert fast["reasoning_preference"] == "fast"


def test_public_router_exposes_only_current_command_contract() -> None:
    public = _build_public_router(
        commands_router,
        _PUBLIC_ROUTE_METHODS["commands"],
    )
    routes = {route.path for route in public.routes}

    assert routes == {"/", "/run", "/run-skill-as-background"}


@pytest.mark.asyncio
async def test_run_command_returns_result_and_persists(client):
    import json

    c, store = client
    response = c.post(
        "/api/commands/run",
        json={
            "idempotency_key": "submitted",
            "session_id": "s1",
            "tool_name": "echo",
            "arguments": {"text": "hello"},
            "invocation_text": "/echo text=hello",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True
    assert response.json()["output"] == "hello"
    invocation, result = await store.list_messages(session_id="s1")
    assert (invocation.role, invocation.message_kind, invocation.content_text) == (
        "user",
        "command_invocation",
        "/echo text=hello",
    )
    assert (result.role, result.message_kind, result.content_text) == (
        "tool",
        "command_result",
        "hello",
    )
    assert invocation.turn_id == result.turn_id and invocation.turn_id
    assert invocation.user_id == result.user_id == "local_user"
    assert invocation.session_id == result.session_id == "s1"
    assert json.loads(invocation.payload_json)["command"] == {"tool_name": "echo", "arguments": {"text": "hello"}}
    payload = json.loads(result.payload_json)["command_result"]
    assert payload["invocation_message_id"] == invocation.message_id
    assert payload["arguments"] == {"text": "hello"}
    assert payload["success"] is True and payload["error"] is None
    assert await store.list_messages(session_id="unrelated") == []


def test_run_command_rejects_unknown_tool(client):
    c, _ = client
    r = c.post(
        "/api/commands/run",
        json={
            "idempotency_key": "submitted",
            "session_id": "s1",
            "tool_name": "nope",
            "arguments": {},
            "invocation_text": "/nope",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is False
    assert body["error_code"] in (
        ToolErrorCode.PERMISSION_DENIED.value,
        ToolErrorCode.TOOL_NOT_FOUND.value,
    )


@pytest.mark.asyncio
async def test_command_resubmission_preserves_terminal_identity_and_owner(client):
    c, store = client
    path = "/api/commands/run"
    payload = {"session_id": "s1", "tool_name": "echo", "arguments": {"text": "hello"}}
    assert c.post(path, json=payload).status_code == 422
    for key in ("", "unsafe.key", "x" * 129):
        assert c.post(path, json={**payload, "idempotency_key": key}).status_code == 422
    payload["idempotency_key"] = "turn_123-abc"
    response = c.post(path, json=payload)
    assert response.status_code == 200
    await store.shutdown()
    await store.initialize()
    assert c.post(path, json=payload).json() == response.json()
    for change in (
        {"user_id": "stranger"}, {"session_id": "unrelated"}, {"workspace_path": "/new"},
        {"tool_name": "nope"}, {"arguments": {"text": "other"}}, {"invocation_text": "other"},
    ):
        assert c.post(path, json={**payload, **change}).status_code == 409
    assert len(await store.list_messages(session_id="s1")) == 2
    assert await store.list_messages(session_id="unrelated") == []
