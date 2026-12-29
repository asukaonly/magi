"""Prove exact caller and effect admission through asynchronous plugin boundaries."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.runtime import OperationResult
from magi_plugin_sdk.tools import Tool, ToolSchema

from magi.agent.execution.action_binding import ToolEffectReceipt
from magi.agent.execution.tool_invocation_service import InvocationContext, ToolCall, ToolInvocationService
from magi.core.tool_context import ToolExecutionContext
from magi.events.domain_payloads import TaskContext
from magi.plugins.operation_authorization import build_host_invocation
from magi.tools.effect_ledger import ToolEffectState

from test_operation_runtime import setup as setup, spec


def _context(approve, receipt):
    return InvocationContext(
        "plugin", TaskContext("s", "t", "job", "local_user"),
        ToolExecutionContext(agent_id="assistant"), authorize_call=approve, effect_receipt=receipt,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("current", [True, False])
async def test_authorizer_protects_the_actual_invocation_not_the_unbound_caller(setup, current):
    registry, tools, _, _ = setup
    handler = AsyncMock(return_value=OperationResult(status="succeeded", value={"receipt": "ok"}))
    registry.register(plugin_id="test", connection_id="conn_a", spec=spec(), handler=handler)
    observed = []

    async def approve(call, execution):
        observed.append(execution.invocation)
        execution.protect_input(call.name, call.args, lambda: current)

    receipt = ToolEffectReceipt()
    original = _context(approve, receipt)
    result = await ToolInvocationService(tools).invoke(ToolCall("conn_a:send", {"payload": 1}), original)
    assert original.execution_context.invocation is None
    assert len(observed) == 1 and observed[0].principal_id == "local_user"
    assert observed[0].session_id == "s" and observed[0].task_id == "job"
    assert result.success is current
    if current:
        assert receipt.state is ToolEffectState.SUCCEEDED
        assert handler.await_args.args[1].invocation == observed[0]
    else:
        assert receipt.state is ToolEffectState.FAILED_NO_EFFECT
        assert result.error_code == "POLICY_BLOCKED"
        handler.assert_not_called()


class _Write(Tool):
    def _init_schema(self):
        api = spec()
        self.schema = ToolSchema(
            name=api.operation_id, category="test", description=api.description, input_schema=api.input_schema,
            output_schema=api.output_schema, effect_class=api.effect, effect_replay_policy=api.replay,
        )

    async def execute(self, parameters, context):
        pytest.fail("A revoked plugin operation entered its handler")


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["approval", "admission", "validation", "settings", "grant", "mutation"])
async def test_connection_and_grant_must_remain_current_until_handler_entry(setup, stage, monkeypatch):
    registry, tools, ledger, connections = setup
    granted = True
    registry._authorize = lambda *_: granted

    def change_revision():
        connections["conn_a"] = connections["conn_a"].model_copy(update={"revision": 1})

    async def approve(call, execution):
        if stage == "approval":
            change_revision()

    begin = ledger.begin_tool_effect

    async def admit(*args, **kwargs):
        result = await begin(*args, **kwargs)
        if stage == "admission":
            change_revision()
        return result

    async def validate(parameters):
        nonlocal granted
        if stage == "validation":
            change_revision()
        if stage == "settings":
            connections["conn_a"].settings["destination"] = "other"
        if stage == "grant":
            granted = False
        if stage == "mutation":
            parameters["payload"] = 7
        return True, None

    monkeypatch.setattr(ledger, "begin_tool_effect", admit)
    target = _Write()
    target.validate_parameters = AsyncMock(side_effect=validate)
    registry.register_tool(plugin_id="test", connection_id="conn_a", tool_class=_Write, tool_instance=target)
    receipt = ToolEffectReceipt()
    result = await ToolInvocationService(tools).invoke(
        ToolCall("conn_a:send", {"payload": 1}), _context(approve, receipt),
    )
    assert not result.success
    code = {"mutation": "INVALID_PARAMETERS", "grant": "PERMISSION_DENIED"}.get(stage, "OPERATION_REVOKED")
    assert result.error_code == code
    assert target.validate_parameters.await_count == int(stage not in {"approval", "admission"})
    assert receipt.state is (None if stage == "approval" else ToolEffectState.FAILED_NO_EFFECT)
    assert await ledger.list_unresolved_tool_effects() == []


@pytest.mark.asyncio
async def test_stale_operation_cannot_dispatch_a_replacement_with_the_same_name(setup):
    registry, tools, _, connections = setup
    handler = AsyncMock()
    registry.register(plugin_id="test", connection_id="conn_a", spec=spec(), handler=handler)
    assert tools.unregister("conn_a:send", owner_id="conn_a")
    tools.register(_Write, registered_name="conn_a:send")
    result = await registry.invoke(
        "conn_a", "send", {"payload": 1},
        identity=build_host_invocation(connections["conn_a"], trigger="user"),
    )
    assert result.error_code == "OPERATION_REVOKED"
    handler.assert_not_called()
