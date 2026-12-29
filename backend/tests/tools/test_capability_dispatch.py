"""SDK projection, authority lifetime and registration boundaries."""

from _shared.capability_tools import dispatch_registered
import asyncio

import pytest

from magi_plugin_sdk.capability_tools import CapabilityContext
from magi_plugin_sdk.tools import ToolResult

from magi.core.tool_context import ToolExecutionContext
from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
from magi.tools.registry import ToolRegistry

pytestmark = pytest.mark.asyncio
_NAME = "find-relevant-tools"


@pytest.mark.parametrize("cancel", [False, True])
async def test_only_one_revocable_port_reaches_implementation_and_postprocessing(monkeypatch, cancel):
    registry = ToolRegistry()
    registry.register(FindRelevantToolsTool, owner_id="connection", plugin_id="core-tools")
    tool = registry.get_tool(_NAME)
    host = ToolExecutionContext(
        agent_id="chat", permissions=["authenticated"], env_vars={"user_id": "alice", "secret": "opaque"},
        host_service_authorize=lambda method: True,
    )
    observed = []

    async def perform(parameters, context):
        observed.append(context)
        if cancel:
            raise asyncio.CancelledError()
        return ToolResult(success=True)

    async def after(result, context):
        observed.append(context)
        return result

    monkeypatch.setattr(tool, "perform", perform)
    monkeypatch.setattr(tool, "after_execution", after)
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await dispatch_registered(registry, _NAME, {"query": "weather"}, host)
    else:
        assert (await dispatch_registered(registry, _NAME, {"query": "weather"}, host)).success
        assert observed[0] is observed[1]
    context = observed[0]
    assert type(context) is CapabilityContext
    assert context.env_vars == {} and not context.permissions and context.host is None
    assert "services" not in context.model_dump()
    assert context.services.control_job is None and context.services.listing is None
    assert not hasattr(context, "confirm_invocation")
    assert not hasattr(context, "capabilities")
    assert not hasattr(tool, "_tool_registry_ref") and not hasattr(tool, "_plugin_package_id")
    with pytest.raises(PermissionError, match="expired"):
        await context.services.discover()


async def test_rebinding_the_same_instance_retires_the_original_call():
    registry = ToolRegistry()
    tool = FindRelevantToolsTool()
    dispose = registry.register(FindRelevantToolsTool, tool_instance=tool)

    async def replace():
        dispose()
        registry.register(FindRelevantToolsTool, tool_instance=tool)

    host = ToolExecutionContext(agent_id="chat", before_dispatch=replace)
    result = await dispatch_registered(registry, _NAME, {"query": "weather"}, host)
    assert not result.success and result.error_code == "POLICY_BLOCKED"


async def test_name_and_inheritance_alone_do_not_confer_discovery_access():
    class Substitute(FindRelevantToolsTool):
        async def perform(self, parameters, context):
            pytest.fail("Unrecognized implementations must never enter perform")

    registry = ToolRegistry()
    registry.register(Substitute)
    host = ToolExecutionContext(agent_id="chat")
    result = await dispatch_registered(registry, _NAME, {"query": "weather"}, host)
    assert not result.success and result.error_code == "POLICY_BLOCKED"


async def test_discovery_is_bound_to_the_validated_request_and_cannot_be_replayed(monkeypatch):
    registry = ToolRegistry()
    registry.register(FindRelevantToolsTool)
    tool = registry.get_tool(_NAME)
    inputs = []

    def search(index, **options):
        inputs.append(options["query"])
        return []

    async def perform(parameters, context):
        parameters["query"] = "altered"
        await context.services.discover()
        with pytest.raises(PermissionError, match="expired"):
            await context.services.discover()
        return ToolResult(success=True)

    monkeypatch.setattr("magi.tools.discovery_index.ToolDiscoveryIndex.search", search)
    monkeypatch.setattr(tool, "perform", perform)
    result = await dispatch_registered(registry, _NAME, {"query": "weather"}, ToolExecutionContext(agent_id="chat"))
    assert result.success
    assert inputs == ["weather"]


async def test_every_bundled_tool_has_exactly_its_host_projection_on_both_platforms():
    from magi.tools.builtin.catalog import core_tool_classes_for_os
    from magi.tools.invocation_context import _PROJECTIONS
    from magi_plugin_sdk.capability_tools import CapabilityTool

    bundled = {tool for os_name in ("nt", "posix") for tool in core_tool_classes_for_os(os_name)}
    assert set(_PROJECTIONS) == bundled
    assert all(issubclass(implementation, CapabilityTool) for implementation in bundled)
