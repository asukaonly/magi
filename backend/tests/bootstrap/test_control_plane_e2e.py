"""End-to-end test: gate() suspends → REST resolves → gate() returns ALLOWED.

This wires the real ``ControlPlaneModule`` (bootstrap path), mounts
the real ``control_router``, and exercises the full production
control-plane loop without any mock prompter. It validates:

* The module's DI overrides are actually picked up by the REST
  router (no monkeypatching).
* ``BrokeredPermissionPrompter`` registers the request, the poll
  endpoint surfaces it, the REST response resolves the broker, and
  the gateway returns the user's decision.
* Session-scope rule persisted by the gateway is found on a
  subsequent reusable invocation. Destructive grants must prompt again.
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from _shared.db_schema import apply_chain_schema
from magi.control.permission.contracts import (
    PermissionOutcome,
    ToolOrigin,
)
from magi.api.routers.control import control_router
from magi.api.routes import _build_public_router, _PUBLIC_ROUTE_METHODS
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.bootstrap.control_plane import ControlPlaneModule
from magi.control.permission.provider import get_permission_gateway


class _FakeRuntimePaths:
    def __init__(self, base) -> None:
        self.runtime_dir = base
        self.runtime_trace_db_path = base / "runtime_trace.db"
        apply_chain_schema("permission_rules", base / "permission_rules.db")
        apply_chain_schema("runtime_trace", self.runtime_trace_db_path)


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool", "arguments", "once"), [
    ("project_publish", {"id": "example"}, False),
    ("bash", {"command": "rm -rf ~/tmp/project-x"}, True),
])
async def test_gate_reuses_session_rule_only_for_reusable_approval(tmp_path, tool, arguments, once) -> None:
    context = RuntimeBootstrapContext()
    context.core.runtime_paths = _FakeRuntimePaths(tmp_path)
    module = ControlPlaneModule(context)
    await module.init()
    try:
        gateway = get_permission_gateway()

        app = FastAPI()
        app.include_router(
            _build_public_router(control_router, _PUBLIC_ROUTE_METHODS["control"]),
            prefix="/api/control",
        )
        transport = ASGITransport(app=app)

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            unknown = await client.post(
                "/api/control/permission/does-not-exist/respond", json={"outcome": "allow"}
            )
            assert unknown.status_code == 404
            def prompt():
                return asyncio.create_task(gateway.gate(
                    tool_name=tool, arguments=arguments, agent_id="chat", origin=ToolOrigin.CHAT,
                    session_id="sess-e2e", tool_is_dangerous=True,
                ))

            gate_task = prompt()
            # Wait up to 2s for the request to appear in the pending list.
            request_id: str | None = None
            for _ in range(200):
                resp = await client.get("/api/control/sessions/sess-e2e/permissions")
                assert resp.status_code == 200
                items = resp.json()["items"]
                if items:
                    request_id = items[0]["request_id"]
                    assert items[0]["tool_name"] == tool
                    assert items[0]["allow_once_only"] is once
                    assert items[0]["risk_level"] in {"high", "destructive"}
                    break
                await asyncio.sleep(0.01)
            assert request_id is not None, "pending permission never surfaced"

            # User approves with session scope.
            resp = await client.post(
                f"/api/control/permission/{request_id}/respond",
                json={"outcome": "allow", "scope": "session"},
            )
            assert resp.status_code == 200
            assert resp.json() == {"resolved": True, "request_id": request_id}

            decision = await asyncio.wait_for(gate_task, timeout=2.0)
            assert decision.outcome is PermissionOutcome.ALLOWED
            assert decision.source == "user"
            assert (decision.recorded_rule is None) is once

            # Registry was cleared after resolution.
            resp = await client.get("/api/control/sessions/sess-e2e/permissions")
            assert resp.json()["items"] == []

            second = prompt()
            if once:
                # A stale client selecting session scope cannot widen a destructive grant.
                for _ in range(200):
                    items = (await client.get("/api/control/sessions/sess-e2e/permissions")).json()["items"]
                    if items:
                        break
                    await asyncio.sleep(0.01)
                assert len(items) == 1 and items[0]["request_id"] != request_id
                resp = await client.post(
                    f"/api/control/permission/{items[0]['request_id']}/respond", json={"outcome": "deny"},
                )
                assert resp.status_code == 200
                assert (await asyncio.wait_for(second, 2.0)).outcome is PermissionOutcome.DENIED
            else:
                decision2 = await asyncio.wait_for(second, 2.0)
                assert decision2.outcome is PermissionOutcome.ALLOWED
                assert decision2.source.startswith("rule:")
    finally:
        await module.shutdown()


@pytest.mark.asyncio
async def test_public_rest_denial_resolves_pending_gateway_decision(tmp_path) -> None:
    context = RuntimeBootstrapContext()
    context.core.runtime_paths = _FakeRuntimePaths(tmp_path)
    module = ControlPlaneModule(context)
    await module.init()
    try:
        gateway = get_permission_gateway()
        app = FastAPI()
        app.include_router(
            _build_public_router(control_router, _PUBLIC_ROUTE_METHODS["control"]),
            prefix="/api/control",
        )
        transport = ASGITransport(app=app)

        async with AsyncClient(transport=transport, base_url="http://test") as client:
            gate_task = asyncio.create_task(
                gateway.gate(
                    tool_name="bash",
                    # Default mode is HIGH_ONLY: a plain `rm file` classifies
                    # as medium risk and auto-allows; only HIGH-risk commands
                    # (e.g. rm -rf) still prompt the user.
                    arguments={"command": "rm -rf ~/tmp/project-y"},
                    agent_id="chat",
                    origin=ToolOrigin.CHAT,
                    session_id="sess-deny",
                    tool_is_dangerous=True,
                )
            )

            request_id: str | None = None
            for _ in range(200):
                items = (await client.get("/api/control/sessions/sess-deny/permissions")).json()[
                    "items"
                ]
                if items:
                    request_id = items[0]["request_id"]
                    break
                await asyncio.sleep(0.01)
            assert request_id is not None

            resp = await client.post(
                f"/api/control/permission/{request_id}/respond",
                json={"outcome": "deny", "reason": "not right now"},
            )
            assert resp.status_code == 200

            decision = await asyncio.wait_for(gate_task, timeout=2.0)
            assert decision.outcome is PermissionOutcome.DENIED
            assert decision.source == "user"
            assert decision.reason == "not right now"
    finally:
        await module.shutdown()
