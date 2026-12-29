"""Gate: the composition-root registrar puts the agent tool in the registry.

Phase 5 Task 3 relocated ``agent_tool`` out of the core-tools plugin scope into
``magi.agent.runtime_tools`` (L12) and host-registers it from the composition
root (``magi.bootstrap.runtime_tools``). These tests prove registration works
*without* a full backend startup, so a regression that silently drops the
registrar would fail here rather than in production (where it would break
sub-agent spawning).
"""

from __future__ import annotations

from magi.agent.batch.tools import (
    BatchControlTool,
    BatchCreateTool,
    BatchItemUpdateTool,
    BatchReviewTool,
)
from magi.agent.runtime_tools import AgentTool
from magi.bootstrap.runtime_tools import register_runtime_tools
from magi.tools.registry import ToolRegistry


def test_registrar_registers_agent_tool_into_fresh_registry() -> None:
    """register_runtime_tools must place the `agent` tool in a fresh registry."""
    registry = ToolRegistry()

    # Pre-condition: a brand-new registry does not have the agent tool.
    assert registry.get_tool("agent") is None

    registered = register_runtime_tools(registry).names

    assert "agent" in registered
    tool = registry.get_tool("agent")
    assert tool is not None
    assert isinstance(tool, AgentTool)


def test_registrar_registers_batch_tools_into_fresh_registry() -> None:
    """Issue #11: batch tools moved out of the core-tools plugin scope into
    ``magi.agent.batch.tools`` (L12 runtime-control) and are host-registered
    from the composition root. This proves the relocation did NOT de-register
    them — the key risk of the move.
    """
    registry = ToolRegistry()

    for name in ("batch_control", "batch_create", "batch_item_update", "batch_review"):
        assert registry.get_tool(name) is None

    registered = register_runtime_tools(registry).names

    for name, cls in (
        ("batch_control", BatchControlTool),
        ("batch_create", BatchCreateTool),
        ("batch_item_update", BatchItemUpdateTool),
        ("batch_review", BatchReviewTool),
    ):
        assert name in registered
        tool = registry.get_tool(name)
        assert tool is not None
        assert isinstance(tool, cls)


def test_runtime_controls_are_independent_of_plugin_registration_and_cleanup() -> None:
    from contextlib import ExitStack
    from magi.control.tools import CONTROL_TOOL_CLASSES
    from magi.tools.builtin.catalog import CORE_TOOL_CLASSES

    registry = ToolRegistry()
    assert set(CONTROL_TOOL_CLASSES).isdisjoint(CORE_TOOL_CLASSES)
    with ExitStack() as plugin:
        for tool in CORE_TOOL_CLASSES:
            plugin.callback(registry.register(tool, owner_id="plugin"))
        core = set(registry.list_tools())
        registration = register_runtime_tools(registry)
        assert set(registration.names).isdisjoint(core)
    for control in CONTROL_TOOL_CLASSES:
        assert isinstance(registry.get_tool(control().get_schema().name), control)
    assert registry.unregister("agent")
    registry.register(AgentTool)
    replacement = registry.get_tool("agent")
    registration.close()
    registration.close()
    assert registry.list_tools() == ["agent"]
    assert registry.get_tool("agent") is replacement


def test_conflict_during_registration_unwinds_only_added_tools() -> None:
    import pytest

    registry = ToolRegistry()
    registry.register(AgentTool)
    with pytest.raises(ValueError, match="already registered"):
        register_runtime_tools(registry)
    assert registry.list_tools() == ["agent"]
