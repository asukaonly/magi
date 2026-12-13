from __future__ import annotations

import pytest

from magi.bootstrap.context import RuntimeBootstrapContext
from magi.bootstrap.exports import RuntimeExportsModule, build_capability_exports
from magi.core.container import get_container


@pytest.mark.asyncio
async def test_runtime_exports_register_runtime_trace_store() -> None:
    context = RuntimeBootstrapContext()
    context.runtime_commands.runtime_command_queue = object()
    context.message_bus.message_bus = object()
    context.chat.store = object()
    context.chat.projector = object()
    context.agent_runtime.agent_runtime = object()
    context.memory.memory_integration = object()
    context.memory.unified_memory = object()
    context.memory.hybrid_retrieval_service = object()
    context.plugins.plugin_manager = object()
    context.plugins.plugin_projection_service = object()
    context.plugins.source_registry = object()
    context.runtime_trace.store = object()

    container = get_container()
    container.runtime_trace_store.reset_override()
    container.hybrid_retrieval_service.reset_override()
    from magi.bootstrap.tool_capabilities import (
        build_tool_capabilities as build_host_tool_capabilities,
        reset_tool_capabilities,
    )
    from magi.tools.capabilities import (
        build_tool_capabilities,
        reset_tool_capabilities_provider,
    )

    reset_tool_capabilities()
    reset_tool_capabilities_provider()

    exports = {module.name: module for module in build_capability_exports(context)}
    base = exports["runtime_base_exports"]
    memory = exports["runtime_memory_exports"]
    await base.init()
    await memory.init()
    module = RuntimeExportsModule(context)

    try:
        assert container.hybrid_retrieval_service() is context.memory.hybrid_retrieval_service
        await module.init()
        try:
            assert container.runtime_trace_store() is context.runtime_trace.store
            assert container.runtime_trace_store.overridden
            context.memory.hybrid_retrieval_service = object()
            assert container.hybrid_retrieval_service() is context.memory.hybrid_retrieval_service
            assert build_tool_capabilities() is build_host_tool_capabilities()
        finally:
            await module.shutdown()
        assert container.hybrid_retrieval_service() is context.memory.hybrid_retrieval_service
        assert container.hybrid_retrieval_service.overridden
    finally:
        await memory.shutdown()
        await base.shutdown()
        reset_tool_capabilities_provider()
        reset_tool_capabilities()
    assert not container.hybrid_retrieval_service.overridden
