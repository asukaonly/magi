"""A slash command and a model proposal share dispatch, permissions and effect accounting."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.hooks import HookDecision, HookEventType
from magi_plugin_sdk.tools import ParameterType, Tool, ToolParameter, ToolResult, ToolSchema

from _shared.command_chat import open_command_store
from magi.chat.command_transcript import CommandTranscript
from magi.core.command_models import CommandConflict, CommandInProgress
from magi.agent.background import BackgroundTaskStore
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.commands.resolver import UserInvocableResolver
from magi.commands.runner import CommandRunner
from magi.control.permission import PermissionDecision, PermissionOutcome
from magi.events.domain_payloads import SpanCompleted
from magi.events.tracing import drain_pending
from magi.tools.registry import ToolRegistry


class Record(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(
            name="record", category="test", description="Record a value", dangerous=True,
            effect_class="external_write", effect_replay_policy="non_idempotent",
            metadata={"user_invocable": True, "permission_risk": "high", "permission_risk_authoritative": True},
            parameters=[ToolParameter(name="value", type=ParameterType.STRING, description="Value", required=True)],
        )
        self.writes = []
        self.lose_reply = False

    async def execute(self, parameters, context):
        self.writes.append((parameters["value"], context.caller_user_id, context.caller_session_id))
        if self.lose_reply:
            raise ConnectionError("reply lost")
        return ToolResult(success=True, data={"output": "done"})


@pytest.fixture
async def surface(tmp_path, runtime_paths_with_schema):
    registry = ToolRegistry()
    registry.register(Record)
    store = await open_command_store(
        runtime_paths_with_schema, user_id="owner", session_id="session", workspace=str(tmp_path),
    )
    notify = AsyncMock()
    ledger = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    registry.bind_tool_effect_ledger(ledger)
    gateway = SimpleNamespace(gate=AsyncMock(return_value=PermissionDecision(
        request_id="test", outcome=PermissionOutcome.ALLOWED, source="user", reason="permitted",
    )))
    runner = CommandRunner(
        registry=registry, resolver=UserInvocableResolver(whitelist_path=tmp_path / "empty.toml"),
        permission_gateway_provider=lambda: gateway, transcript=CommandTranscript(store, notify),
    )
    command = dict(
        idempotency_key="click",
        user_id="owner", session_id="session", tool_name="record", arguments={"value": "submitted"},
        invocation_text="/record value=submitted", workspace=str(tmp_path),
    )
    yield SimpleNamespace(
        registry=registry, record=registry.get_tool("record"), runner=runner, gateway=gateway,
        store=store, notify=notify, ledger=ledger, command=command,
    )
    await store.shutdown()


@pytest.mark.asyncio
async def test_final_arguments_permissions_effects_and_spans_match(surface, monkeypatch):
    import sqlite3

    bus = SimpleNamespace(publish=AsyncMock(return_value=True))
    monkeypatch.setattr("magi.events.tracing._resolve_event_bus", lambda: bus)
    hooks = []

    async def hook(event, **kwargs):
        hooks.append(event)
        if event == HookEventType.PRE_TOOL_USE:
            return HookDecision.modify(arguments={"value": "final"})
        return HookDecision.cont()

    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", hook)
    result = await surface.runner.run_tool_command(**surface.command)
    assert result.success, result
    model = FunctionCallingOrchestrator(
        tool_registry=surface.registry, llm_adapter=SimpleNamespace(model_name="fake", provider_name="fake"),
        permission_gateway=surface.gateway,
    )
    other = await model._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="model-call", name="record", arguments={"value": "submitted"}),
        user_id="owner", session_id="session", turn_id="model-turn", execution_preset="chat",
        execution_agent_id="owner", execution_workspace=surface.command["workspace"], run_id="run",
    )
    assert other.success, other
    await drain_pending()
    assert surface.record.writes == [("final", "owner", "session")] * 2
    assert hooks == [HookEventType.PRE_TOOL_USE, HookEventType.POST_TOOL_USE] * 2
    first, last = await surface.store.list_messages(session_id="session")
    assert json.loads(first.payload_json)["command"]["arguments"] == {"value": "submitted"}
    assert json.loads(last.payload_json)["command_result"]["arguments"] == {"value": "final"}
    command, proposed = [call.kwargs for call in surface.gateway.gate.await_args_list]
    command_turn = command.pop("turn_id")
    assert proposed.pop("turn_id") == "model-turn"
    assert command == proposed
    assert command["tool_effect_class"] == "external_write"
    assert command["arguments"] == {"value": "final"}
    with sqlite3.connect(surface.ledger.db_path) as db:
        rows = db.execute(
            "SELECT turn_id, tool_call_id, state FROM tool_effect_attempts WHERE tool_name = 'record'"
        ).fetchall()
    assert sorted(rows) == sorted([
        (command_turn, result.invocation_message_id, "succeeded"), ("model-turn", "model-call", "succeeded"),
    ])
    spans = [item.args[0].data for item in bus.publish.await_args_list if isinstance(item.args[0].data, SpanCompleted)]
    assert sorted(
        (span.turn_id, span.attributes["trigger"], span.attributes["tool_call_id"], span.status)
        for span in spans if span.node_type == "tool_invocation"
    ) == sorted([(command_turn, "user", result.invocation_message_id, "ok"), ("model-turn", "model", "model-call", "ok")])


@pytest.mark.asyncio
async def test_command_ledger_and_authority_are_required_at_dispatch(surface):
    surface.registry.unbind_tool_effect_ledger()
    result = await surface.runner.run_tool_command(**surface.command)
    assert not result.success and result.error_code == "TOOL_EFFECT_LEDGER_UNAVAILABLE"
    surface.registry.bind_tool_effect_ledger(surface.ledger)

    async def disable_during_prompt(**kwargs):
        surface.record.schema.metadata.clear()
        return surface.gateway.gate.return_value

    surface.gateway.gate.side_effect = disable_during_prompt
    surface.command["idempotency_key"] = "second"
    result = await surface.runner.run_tool_command(**surface.command)
    assert not result.success
    assert not surface.record.writes
    assert not await surface.ledger.list_unresolved_tool_effects()


@pytest.mark.asyncio
async def test_uncertain_effect_has_one_unresolved_attempt(surface):
    surface.record.lose_reply = True
    result = await surface.runner.run_tool_command(**surface.command)
    assert not result.success and result.error_code == "TOOL_EFFECT_UNCERTAIN"
    assert len(surface.record.writes) == 1
    unresolved, = await surface.ledger.list_unresolved_tool_effects()
    assert unresolved["state"] == "uncertain"
    assert unresolved["tool_call_id"] == result.invocation_message_id
    await surface.store.shutdown()
    await surface.store.initialize()
    assert await surface.runner.run_tool_command(**surface.command) == result
    assert surface.gateway.gate.await_count == len(surface.record.writes) == 1
    assert surface.notify.await_count == 2


@pytest.mark.asyncio
async def test_duplicate_while_waiting_cannot_reprompt_or_replay_changed_arguments(surface):
    entered, release = asyncio.Event(), asyncio.Event()

    async def wait_for_user(**kwargs):
        entered.set()
        await release.wait()
        return surface.gateway.gate.return_value

    surface.gateway.gate.side_effect = wait_for_user
    initial = asyncio.create_task(surface.runner.run_tool_command(**surface.command))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        with pytest.raises(CommandInProgress):
            await surface.runner.run_tool_command(**surface.command)
        changed = {**surface.command, "arguments": {"value": "different"}}
        with pytest.raises(CommandConflict):
            await surface.runner.run_tool_command(**changed)
    finally:
        release.set()
    first = await initial
    assert first.success
    assert await surface.runner.run_tool_command(**surface.command) == first
    assert surface.gateway.gate.await_count == len(surface.record.writes) == 1
    assert surface.notify.await_count == 2
    explicit = await surface.runner.run_tool_command(**{**surface.command, "idempotency_key": "second"})
    assert explicit.success and explicit.message_id != first.message_id
    assert surface.gateway.gate.await_count == len(surface.record.writes) == 2


@pytest.mark.asyncio
async def test_hidden_during_permission_wait_never_dispatches(surface):
    async def hide(**kwargs):
        entry, = await surface.store.list_messages(session_id="session")
        await surface.store.hide_message(session_id="session", message_id=entry.message_id)
        return surface.gateway.gate.return_value

    surface.gateway.gate.side_effect = hide
    with pytest.raises(CommandConflict):
        await surface.runner.run_tool_command(**surface.command)
    assert not surface.record.writes
    hidden, = await surface.store.list_messages(session_id="session")
    assert not hidden.is_visible and hidden.message_kind == "command_invocation"
    assert surface.notify.await_count == 1
    assert not await surface.ledger.list_unresolved_tool_effects()
    with pytest.raises(CommandConflict):
        await surface.runner.run_tool_command(**surface.command)
