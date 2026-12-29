"""Check hook inventory through the production allowlist."""

from dependency_injector import providers
from fastapi import FastAPI
from fastapi.testclient import TestClient
from magi_plugin_sdk.hooks import HookEventType

from magi.api.routers.hooks import hooks_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.core.container import get_container
from magi.hooks.registry import HookRegistry


def test_public_inventory_tracks_registration_ownership_without_executable_state():
    app = FastAPI()
    app.include_router(_build_public_router(hooks_router, _PUBLIC_ROUTE_METHODS["hooks"]))
    registry = HookRegistry()

    async def private_command(ctx):
        raise AssertionError("An inventory read must never dispatch a hook")

    event = HookEventType.PRE_TOOL_USE
    dispose = registry.register(event, private_command, matcher="read", source="plugin:first")
    registry.register(event, private_command, matcher="write", source="hooks.json:PreToolUse")
    entries = [
        {"event_type": "PreToolUse", "matcher": "read", "source": "plugin:first"},
        {"event_type": "PreToolUse", "matcher": "write", "source": "hooks.json:PreToolUse"},
    ]
    provider = get_container().hook_registry
    with TestClient(app) as client:
        with provider.override(providers.Object(registry)):
            assert client.get("/api/hooks").json() == {"total": 2, "entries": entries}
            dispose()
            assert client.get("/api/hooks").json() == {"total": 1, "entries": entries[1:]}
            registry.clear()
            assert client.get("/api/hooks").json() == {"total": 0, "entries": []}
        with provider.override(providers.Object(None)):
            assert client.get("/api/hooks").status_code == 503
