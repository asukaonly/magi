"""User-content clear boundary coverage for long-lived tool instances."""

from __future__ import annotations

from _shared.capability_tools import dispatch_registered
import asyncio
from typing import Any

import pytest

from magi.agent.execution.child_preset import ChildRunPreset
from magi.agent.runtime_tools import AgentTool
from magi.agent.workers.worker_state import WorkerRunState
from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.builtin.web_search_tool import WebSearchTool
from magi.tools.registry import ToolRegistry
from magi_plugin_sdk.tools import Tool, ToolResult, ToolSchema
from magi.core.tool_context import ToolExecutionContext


class _BlockingTool(Tool):
    def __init__(self) -> None:
        self.started = 0
        self.release_first = asyncio.Event()
        self.release_second = asyncio.Event()
        self.clear_calls = 0
        super().__init__()

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="blocking-test-tool",
            description="Test-only blocking tool",
            category="test",
            parameters=[],
        )

    async def execute(
        self,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        self.started += 1
        if self.started == 1:
            await self.release_first.wait()
        else:
            await self.release_second.wait()
        return ToolResult(success=True, data={"call": self.started})

    async def clear_user_content(self) -> None:
        self.clear_calls += 1


class _NestedChildTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="nested-child-test-tool",
            description="Test-only nested child tool",
            category="test",
            parameters=[],
        )

    async def execute(
        self,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        return ToolResult(success=True, data={"nested": True})


class _NestedParentTool(Tool):
    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry
        self.ready_for_nested = asyncio.Event()
        self.run_nested = asyncio.Event()
        super().__init__()

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="nested-parent-test-tool",
            description="Test-only nested parent tool",
            category="test",
            parameters=[],
        )

    async def execute(
        self,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        self.ready_for_nested.set()
        await self.run_nested.wait()
        return await dispatch_registered(self.registry, "nested-child-test-tool", {}, context)


def _context() -> ToolExecutionContext:
    return ToolExecutionContext(
        agent_id="agent-1",
        env_vars={"user_id": "user-1", "session_id": "session-1"},
    )


@pytest.mark.asyncio
async def test_clear_boundary_drains_old_calls_and_blocks_new_calls() -> None:
    registry = ToolRegistry()
    registry.register(_BlockingTool)
    tool = registry.get_tool("blocking-test-tool")
    assert isinstance(tool, _BlockingTool)

    first = asyncio.create_task(dispatch_registered(registry, "blocking-test-tool", {}, _context()))
    while tool.started < 1:
        await asyncio.sleep(0)

    boundary_entered = asyncio.Event()
    release_boundary = asyncio.Event()

    async def hold_boundary() -> None:
        async with registry.user_content_clear_boundary():
            boundary_entered.set()
            await release_boundary.wait()

    boundary = asyncio.create_task(hold_boundary())
    await asyncio.sleep(0)
    second = asyncio.create_task(dispatch_registered(registry, "blocking-test-tool", {}, _context()))
    await asyncio.sleep(0)

    assert not boundary_entered.is_set()
    assert tool.started == 1

    tool.release_first.set()
    await asyncio.wait_for(boundary_entered.wait(), timeout=1)
    await asyncio.sleep(0)
    assert tool.clear_calls == 1
    assert tool.started == 1

    release_boundary.set()
    await boundary
    while tool.started < 2:
        await asyncio.sleep(0)
    tool.release_second.set()
    await asyncio.gather(first, second)


@pytest.mark.asyncio
async def test_clear_boundary_allows_nested_work_to_drain_without_deadlock() -> None:
    registry = ToolRegistry()
    registry.register(_NestedChildTool)
    registry.register(_NestedParentTool, tool_instance=_NestedParentTool(registry))
    parent = registry.get_tool("nested-parent-test-tool")
    assert isinstance(parent, _NestedParentTool)

    execution = asyncio.create_task(dispatch_registered(registry, "nested-parent-test-tool", {}, _context()))
    await parent.ready_for_nested.wait()

    boundary_entered = asyncio.Event()

    async def clear_content() -> None:
        async with registry.user_content_clear_boundary():
            boundary_entered.set()

    boundary = asyncio.create_task(clear_content())
    await asyncio.sleep(0)
    parent.run_nested.set()

    result = await asyncio.wait_for(execution, timeout=1)
    assert result.success is True
    await asyncio.wait_for(boundary, timeout=1)
    assert boundary_entered.is_set()


@pytest.mark.asyncio
async def test_cancelled_clear_boundary_releases_execution_admission() -> None:
    registry = ToolRegistry()
    registry.register(_BlockingTool)
    tool = registry.get_tool("blocking-test-tool")
    assert isinstance(tool, _BlockingTool)

    first = asyncio.create_task(dispatch_registered(registry, "blocking-test-tool", {}, _context()))
    while tool.started < 1:
        await asyncio.sleep(0)

    async def clear_content() -> None:
        async with registry.user_content_clear_boundary():
            pass

    boundary = asyncio.create_task(clear_content())
    await asyncio.sleep(0)
    boundary.cancel()
    with pytest.raises(asyncio.CancelledError):
        await boundary

    second = asyncio.create_task(dispatch_registered(registry, "blocking-test-tool", {}, _context()))
    while tool.started < 2:
        await asyncio.sleep(0)
    tool.release_second.set()
    result = await asyncio.wait_for(second, timeout=1)
    assert result.success is True

    tool.release_first.set()
    await first


@pytest.mark.asyncio
async def test_clear_boundary_erases_builtin_tool_caches(monkeypatch) -> None:
    registry = ToolRegistry()
    registry.register(WebSearchTool)
    registry.register(WebFetchTool)

    search = registry.get_tool("web-search")
    fetch = registry.get_tool("web-fetch")
    assert isinstance(search, WebSearchTool)
    assert isinstance(fetch, WebFetchTool)

    from unittest.mock import AsyncMock

    from magi.tools.providers.web_fetch import HttpFetchProvider
    from magi.tools.providers.web_search import DuckDuckGoSearchProvider

    query = AsyncMock(return_value={"results": [{"title": "private"}]})
    read = AsyncMock(return_value={"html": "private"})
    monkeypatch.setattr(DuckDuckGoSearchProvider, "execute", query)
    monkeypatch.setattr(HttpFetchProvider, "execute", read)
    monkeypatch.setattr("magi.tools.information_context.blocked_url_target_reason", AsyncMock(return_value=None))

    async def fetch_both():
        context = ToolExecutionContext(agent_id="agent")
        first = await dispatch_registered(registry, "web-search", {"query": "private"}, context)
        second = await dispatch_registered(registry, "web-fetch", {"url": "https://example.com", "mode": "http"}, context)
        assert first.success and second.success

    await fetch_both()
    await fetch_both()
    assert query.await_count == read.await_count == 1
    async with registry.user_content_clear_boundary():
        assert search._cache == fetch._cache == {}
    await fetch_both()
    assert query.await_count == read.await_count == 2


@pytest.mark.asyncio
async def test_worker_manager_clear_cancels_runs_and_erases_retained_content() -> None:
    registry = ToolRegistry()
    registry.register(AgentTool)
    tool = registry.get_tool("agent")
    assert isinstance(tool, AgentTool)
    manager = tool.coordinator
    teardown_started = asyncio.Event()
    release_teardown = asyncio.Event()

    async def wait_for_clear() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            teardown_started.set()
            await release_teardown.wait()
            raise

    worker_task = asyncio.create_task(wait_for_clear())
    state = WorkerRunState(
        worker_id="worker-1",
        child_run_id="child-1",
        preset=ChildRunPreset.READ_ONLY,
        description="private description",
        prompt="private prompt",
        parent_task_agent_type="chat",
        parent_task_agent_id="default",
        target_task_agent_type="chat",
        target_task_agent_id="default",
        user_id="user-1",
        session_id="session-1",
        turn_id="turn-1",
        parent_run_id="run-1",
        owner_run_id="run-1",
        created_at=1.0,
        result={"private": "result"},
        parent_context_summary="private context",
        task=worker_task,
    )
    manager._runs[state.worker_id] = state
    old_key = ("session-1", "run-1", 1)
    new_key = ("session-2", "run-2", 2)
    manager._cancelled_run_keys[old_key] = 1.0

    async def clear_registered_tools() -> None:
        async with registry.user_content_clear_boundary():
            assert not manager._runs
            assert not manager._pending_runs

    clear_task = asyncio.create_task(clear_registered_tools())
    try:
        await asyncio.wait_for(teardown_started.wait(), timeout=2)
        assert not clear_task.done()
        await manager.cancel_run_workers(
            session_id=new_key[0],
            run_id=new_key[1],
            run_revision=new_key[2],
        )
    finally:
        release_teardown.set()
        if not teardown_started.is_set():
            worker_task.cancel()
        await asyncio.gather(worker_task, return_exceptions=True)
        await asyncio.wait_for(clear_task, timeout=2)

    assert manager._runs == {}
    assert old_key not in manager._cancelled_run_keys
    assert new_key in manager._cancelled_run_keys
    assert worker_task.done()
    assert worker_task.cancelled()
