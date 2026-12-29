"""Unit tests for TraceQueryTool."""

import pytest

from _shared.capability_tools import invoke_tool


class TestTraceQueryTool:
    """Tests for recent trace inspection."""


    @pytest.mark.asyncio
    async def test_tool_errors_when_trace_capability_unavailable(self):
        from magi.tools.builtin.trace_query_tool import TraceQueryTool
        from magi.core.tool_context import ToolExecutionContext
        from magi.core.tool_capabilities import ToolCapabilities

        tool = TraceQueryTool()
        env = {"user_id": "local_user", "session_id": "session-1"}

        # capabilities entirely absent
        result = await invoke_tool(tool,
            {"query": "x"},
            ToolExecutionContext(agent_id="chat", env_vars=env, capabilities=None),
        )
        assert result.success is False
        assert result.error_code == "CAPABILITY_UNAVAILABLE"

        # bundle present but no trace port wired
        result = await invoke_tool(tool,
            {"query": "x"},
            ToolExecutionContext(agent_id="chat", env_vars=env, capabilities=ToolCapabilities()),
        )
        assert result.success is False
        assert result.error_code == "CAPABILITY_UNAVAILABLE"

    @pytest.mark.asyncio
    async def test_tool_returns_recent_previous_turn_trace(self):
        from magi.tools.builtin.trace_query_tool import TraceQueryTool
        from magi.core.tool_context import ToolExecutionContext
        from magi.core.tool_capabilities import ToolCapabilities

        class _FakeTraceService:
            async def latest_turn_id(self, *, user_id: str, session_id: str, before_turn_id: str | None):
                assert user_id == "local_user"
                assert session_id == "session-1"
                assert before_turn_id == "turn-current"
                return "turn-prev"

            async def get_trace_snapshot(self, *, user_id: str, session_id: str, turn_id: str):
                assert turn_id == "turn-prev"
                return {
                    "status": "completed",
                    "summary": {
                        "status": "completed",
                        "headline": "Used photo tools",
                        "duration_seconds": 1.25,
                    },
                    "root": {
                        "id": "root",
                        "kind": "turn",
                        "label": "Turn",
                        "status": "completed",
                        "children": [
                            {
                                "id": "tool-1",
                                "kind": "tool",
                                "label": "photo_library_resolve_photo_refs",
                                "status": "completed",
                                "result_preview": "Resolved 2 photo assets",
                                "error": None,
                                "metadata": {
                                    "tool_name": "photo_library_resolve_photo_refs",
                                    "execution_time": 842,
                                    "arguments": {"asset_ref_ids": ["asset-1", "asset-2"]},
                                    "result_json": {"count": 2},
                                },
                                "children": [],
                            }
                        ],
                    },
                }

        tool = TraceQueryTool()
        context = ToolExecutionContext(
            agent_id="chat",
            env_vars={"user_id": "local_user", "session_id": "session-1", "turn_id": "turn-current"},
            capabilities=ToolCapabilities(trace=_FakeTraceService()),
        )

        result = await invoke_tool(tool, {"query": "刚刚用了什么参数和耗时"}, context)

        assert result.success is True
        assert result.data["trace"]["turn_id"] == "turn-prev"
        assert result.data["tool_calls"][0]["tool_name"] == "photo_library_resolve_photo_refs"
        assert result.data["tool_calls"][0]["arguments"] == {"asset_ref_ids": ["asset-1", "asset-2"]}
        assert "duration_ms=842" in result.data["summary_markdown"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("include_arguments", [False, True])
    async def test_trace_filter_excludes_sibling_tools_and_respects_argument_visibility(
        self, include_arguments
    ):
        from magi.tools.builtin.trace_query_tool import TraceQueryTool
        from magi.core.tool_context import ToolExecutionContext
        from magi.core.tool_capabilities import ToolCapabilities

        class _FakeTraceService:
            async def latest_turn_id(self, *, user_id: str, session_id: str, before_turn_id: str | None):
                assert before_turn_id is None
                return "turn-prev"

            async def get_trace_snapshot(self, *, user_id: str, session_id: str, turn_id: str):
                return {
                    "status": "completed",
                    "summary": {"status": "completed", "headline": "Trace"},
                    "root": {
                        "id": "root",
                        "kind": "turn",
                        "label": "Turn",
                        "status": "completed",
                        "children": [
                            {
                                "kind": "tool",
                                "label": "web-search",
                                "status": "completed",
                                "metadata": {
                                    "tool_name": "web-search",
                                    "arguments": {"query": "unrelated"},
                                },
                            },
                            {
                                "id": "tool-1",
                                "kind": "tool",
                                "label": "memory_query",
                                "status": "completed",
                                "result_preview": "ok",
                                "error": None,
                                "metadata": {"tool_name": "memory_query", "arguments": {"query": "x"}},
                                "children": [],
                            },
                        ],
                    },
                }

        tool = TraceQueryTool()
        context = ToolExecutionContext(
            agent_id="chat",
            env_vars={"user_id": "local_user", "session_id": "session-1"},
            capabilities=ToolCapabilities(trace=_FakeTraceService()),
        )

        unfiltered = await invoke_tool(tool, {"query": "inspect", "scope": "latest_session_turn"}, context)
        assert unfiltered.success
        assert {row["tool_name"] for row in unfiltered.data["tool_calls"]} == {
            "memory_query",
            "web-search",
        }
        result = await invoke_tool(tool,
            {
                "query": "memory_query 的参数是什么",
                "tool_name": "memory_query",
                "scope": "latest_session_turn",
                "include_arguments": include_arguments,
            },
            context,
        )

        assert result.success is True
        assert len(result.data["tool_calls"]) == 1
        assert result.data["tool_calls"][0]["tool_name"] == "memory_query"

        row = result.data["tool_calls"][0]
        assert ("arguments" in row) is include_arguments
        if include_arguments:
            assert row["arguments"] == {"query": "x"}
        assert "unrelated" not in result.data["summary_markdown"]
        assert "web-search" not in result.data["summary_markdown"]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["user_id", "session_id"])
async def test_trace_query_cannot_select_a_different_caller_or_escape_history_opt_out(field):
    from magi.tools.builtin.trace_query_tool import TraceQueryTool
    from magi.core.tool_context import ToolExecutionContext

    tool = TraceQueryTool()
    context = ToolExecutionContext(agent_id="chat", env_vars={"user_id": "owner", "session_id": "s"})
    result = await invoke_tool(tool, {"query": "why?", field: "other"}, context)
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
    result = await invoke_tool(tool, {"query": "why?"}, context.model_copy(update={"allow_memory_lookup": False}))
    assert not result.success and result.error_code == "POLICY_BLOCKED"
