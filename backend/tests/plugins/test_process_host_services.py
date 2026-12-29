"""Exercise public typed host services through an actual external worker."""

from _shared.capability_tools import dispatch_registered
import asyncio
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from magi_plugin_sdk.contracts import PluginCapability

from magi.core.tool_capabilities import ToolCapabilities
from magi_plugin_sdk.capability_tools import AskOutcome
from magi.agent.execution.plugin_operation_invoker import build_plugin_operation_invoker
from magi.memory.evidence.recall import PERSON_CHECK_INCOMPLETE
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.plugins.operations import PluginOperationRegistry
from magi.plugins.process_runtime import ProcessPluginProxy, ProcessLimits
from magi.agent.background import BackgroundTaskStore
from magi.tools.registry import ToolRegistry
from test_process_runtime import PLUGIN, plugin_setup as plugin_setup
from test_public_host_services import installed_authority, memory_port


MEMORY_TOOL = '''
from magi_plugin_sdk import MemorySearchRequest
class EchoTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(name="memory_probe", description="Memory", category="test",
            effect_class="read_only", effect_replay_policy="read_only")
    async def execute(self, parameters, context):
        if "memory.search" not in context.host.permitted_methods:
            return ToolResult(success=True, data={"granted":False})
        result = await context.host.memory_search(MemorySearchRequest(query="Fridays", limit=1))
        return ToolResult(success=True, data={"granted":True, "recall":result.model_dump(mode="json"),
            "env":context.env_vars, "has_internal_ports":hasattr(context, "capabilities")})
'''


@pytest.mark.asyncio
@pytest.mark.parametrize(("consented", "bound", "scope"), [
    (True, True, "normal"), (False, True, "normal"), (True, False, "normal"),
    (True, True, "withheld"), (True, True, "incomplete"),
])
async def test_installed_consent_and_governed_recall_cross_real_worker(
    plugin_setup, runtime_paths_with_schema, consented, bound, scope,
):
    manifest, _connection, plugin_context = plugin_setup
    ctx, config, _, authority, _ = installed_authority(mode="trusted_process")
    if not consented:
        config.consented_capabilities = []
    port = memory_port()
    if scope == "incomplete":
        port._service.query.return_value.trace[PERSON_CHECK_INCOMPLETE] = True
    if scope == "withheld":
        ctx = ctx.model_copy(update={"allow_memory_lookup": False})
    ctx.capabilities = ToolCapabilities(memory_query=port)
    manifest = manifest.model_copy(update={"plugin_id": ctx.connection.plugin_id})
    plugin_context = replace(plugin_context, connection=ctx.connection)
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + MEMORY_TOOL)
    proxy = ProcessPluginProxy(manifest, ctx.connection, plugin_context)
    tools = ToolRegistry()
    tools.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    registry = PluginOperationRegistry(tools, invoke_tool=build_plugin_operation_invoker(tools), get_connection=lambda _: ctx.connection, authorize=authority)
    registry.register_tool(plugin_id=manifest.plugin_id, connection_id=ctx.connection.connection_id,
                           tool_class=proxy.get_tools()[0])
    try:
        use = UseContext.capture(
            owner_id="local_user", sender_ref="local_user", persona_id=None, purpose="chat",
            visibility_scope=OWNER_PRIVATE, explicit_lookup=True,
        )
        with bind_use(use) if bound else nullcontext():
            result = await registry.invoke(ctx.connection.connection_id, "memory_probe", {},
                                           identity=ctx.invocation, context=ctx)
        if not bound:
            assert result.status == "failed"
            port._service.query.assert_not_awaited()
            return
        assert result.status == "succeeded", result
        granted = consented and scope != "withheld"
        assert result.value["granted"] is granted
        assert port._service.query.await_count == int(granted)
        if scope == "incomplete":
            assert result.value["recall"]["status"] == "incomplete"
            assert not result.value["recall"]["findings"] and result.value["recall"]["insufficient_evidence"]
        elif granted:
            assert result.value["recall"]["findings"][0]["statement"] == "The user said: only on Fridays."
            assert result.value["env"] == {} and result.value["has_internal_ports"] is False
            assert "/host/private" not in str(result.value)
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_nested_tool_timeouts_wait_for_host_interaction_cleanup(plugin_setup, tmp_path):
    manifest, _connection, plugin_context = plugin_setup
    ctx, config, declaration, authority, _ = installed_authority(mode="trusted_process")
    declaration.capabilities = [PluginCapability(
        capability="interaction_ask", scope=["current_session"], optional=True,
    )]
    config.consented_capabilities = declaration.capabilities
    manifest = manifest.model_copy(update={"plugin_id": ctx.connection.plugin_id})
    plugin_context = replace(plugin_context, connection=ctx.connection)
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + '''
from magi_plugin_sdk import AskUserRequest
class EchoTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(name="ask_probe", description="Ask", category="test", timeout=1,
            effect_class="external_write", effect_replay_policy="non_idempotent")
    async def execute(self, parameters, context):
        reply = await context.host.ask_user(AskUserRequest(question="Which day?", timeout_seconds=300.0))
        return ToolResult(success=True, data=reply.model_dump(mode="json"))
''')
    cleaning, cleaned = asyncio.Event(), asyncio.Event()
    marker = tmp_path / "interaction-cleaned"

    async def ask(request):
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await asyncio.sleep(2)
            marker.write_text("cleaned")
            cleaned.set()

    ctx.capabilities = ToolCapabilities(interaction=ask)
    proxy = ProcessPluginProxy(manifest, ctx.connection, plugin_context)
    tools = ToolRegistry()
    registry = PluginOperationRegistry(tools, invoke_tool=build_plugin_operation_invoker(tools), get_connection=lambda _: ctx.connection, authorize=authority)
    registry.register_tool(plugin_id=manifest.plugin_id, connection_id=ctx.connection.connection_id,
                           tool_class=proxy.get_tools()[0])
    binding = next(iter(registry._entries.values()))
    try:
        result = await dispatch_registered(tools, binding.registered_name, {}, ctx)
        assert not result.success and result.error_code == "TIMEOUT", result
        assert cleaning.is_set() and cleaned.is_set()
        assert marker.read_text() == "cleaned"
        assert not proxy._host_callbacks
    finally:
        await proxy.shutdown()


@pytest.mark.asyncio
async def test_interaction_uses_invocation_deadline_and_original_identity(plugin_setup):
    manifest, _connection, plugin_context = plugin_setup
    ctx, _, _, _, _ = installed_authority(mode="trusted_process")
    manifest = manifest.model_copy(update={"plugin_id": ctx.connection.plugin_id})
    plugin_context = replace(plugin_context, connection=ctx.connection)
    Path(manifest.plugin_dir, "plugin.py").write_text(PLUGIN + '''
from magi_plugin_sdk import AskUserRequest
class EchoTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(name="ask_probe", description="Ask", category="test", timeout=90,
            effect_class="external_write", effect_replay_policy="non_idempotent")
    async def execute(self, parameters, context):
        reply = await context.host.ask_user(AskUserRequest(question="Which day?", timeout_seconds=1.0))
        return ToolResult(success=True, data=reply.model_dump(mode="json"))
''')

    async def answer(request):
        await asyncio.sleep(0.15)
        return AskOutcome(answered=True, answer="Only Fridays.", resolution="user", timed_out=False)

    ask = AsyncMock(side_effect=answer)
    ctx.capabilities = ToolCapabilities(interaction=ask)
    proxy = ProcessPluginProxy(manifest, ctx.connection, plugin_context,
                               limits=ProcessLimits(callback_timeout=0.05))
    try:
        result = await proxy.get_tools()[0]().execute({}, ctx)
        assert result.success and result.data["answer"] == "Only Fridays."
        assert ask.await_args.args[0].user_id == "local_user"
        assert ask.await_args.args[0].session_id == "session"
        assert ask.await_args.args[0].turn_id == "turn"
    finally:
        await proxy.shutdown()
