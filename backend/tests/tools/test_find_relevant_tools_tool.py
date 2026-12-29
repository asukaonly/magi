"""Unit tests for FindRelevantToolsTool."""

from __future__ import annotations

from _shared.capability_tools import dispatch_registered
import json

import pytest


def _make_context_with_memory_query(memory_query_port=None, *, env_vars=None):
    """Build a ToolExecutionContext with an injected memory_query port."""
    from magi.core.tool_context import ToolExecutionContext
    from magi.core.tool_capabilities import ToolCapabilities

    caps = ToolCapabilities(memory_query=memory_query_port)
    return ToolExecutionContext(
        agent_id="test-agent",
        permissions=["authenticated"],
        env_vars=dict(env_vars or {}),
        capabilities=caps,
    )


class TestFindRelevantToolsTool:
    @pytest.mark.asyncio
    async def test_tool_recommends_against_bound_registry_not_global(self) -> None:
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.builtin.weather_tool import WeatherTool
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        registry.register(WeatherTool)
        tool = registry.get_tool("find-relevant-tools")

        assert tool is not None
        # No memory_query port needed; the tool falls back gracefully when None.
        result = await dispatch_registered(registry, "find-relevant-tools",
            {
                "query": "I already know the trip was in Hangzhou on 2025-05-01 and now I need the weather.",
                "limit": 1,
            },
            _make_context_with_memory_query(memory_query_port=None),
        )

        assert result.success is True
        assert result.data["recommended_tools"] == ["weather"]

    @pytest.mark.asyncio
    async def test_tool_discovers_english_calendar_skill_from_chinese_query(self, tmp_path) -> None:
        from magi.tools.builtin.weather_tool import WeatherTool
        from magi.skills.schema import SkillMetadata
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        registry.register(WeatherTool)
        registry.register_skill_index(
            {
                "calendar-availability": SkillMetadata(
                    name="calendar-availability",
                    description="Find calendar availability, free busy slots, meetings, and schedules.",
                    directory=tmp_path,
                    category="calendar",
                    tags=["calendar", "availability", "schedule"],
                )
            }
        )
        tool = registry.get_tool("find-relevant-tools")

        assert tool is not None
        result = await dispatch_registered(registry, "find-relevant-tools",
            {
                "query": "帮我找能看日程空档和会议安排的能力，也可能需要天气",
                "limit": 2,
            },
            _make_context_with_memory_query(memory_query_port=None),
        )

        assert result.success is True
        assert set(result.data["recommended_tools"]) == {"calendar-availability", "weather"}
        assert {row["name"]: row["type"] for row in result.data["recommendations"]} == {
            "calendar-availability": "skill",
            "weather": "tool",
        }

        metrics = result.data["discovery_metrics"]
        assert metrics["candidate_count"] == 2
        assert metrics["recommended_count"] == 2
        assert metrics["candidate_source_counts"] == {"builtin": 1, "skill": 1}
        assert metrics["recommended_source_counts"] == {"builtin": 1, "skill": 1}

    @pytest.mark.asyncio
    async def test_tool_ranks_matching_skill_ahead_of_generic_tool(self, monkeypatch, tmp_path) -> None:
        from magi.skills.schema import SkillMetadata
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.builtin.web_search_tool import WebSearchTool
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        registry.register(WebSearchTool)
        registry.register_skill_index(
            {
                "calendar-availability": SkillMetadata(
                    name="calendar-availability",
                    description="Find calendar availability, free busy slots, meetings, and schedules.",
                    directory=tmp_path,
                    category="calendar",
                    tags=["calendar", "availability", "schedule"],
                )
            }
        )
        tool = registry.get_tool("find-relevant-tools")

        assert tool is not None

        from unittest.mock import patch
        from magi.tools.discovery_index import ToolDiscoveryIndex

        candidates = [
            {
                "name": "web-search",
                "tool": "web-search",
                "type": "tool",
                "source": "builtin",
                "reason": "generic search",
                "score": 0.2,
            },
            {
                "name": "calendar-availability",
                "type": "skill",
                "source": "skill",
                "reason": "calendar slots",
                "score": 0.8,
            },
        ]
        with patch.object(ToolDiscoveryIndex, "search", return_value=candidates) as search:
            result = await dispatch_registered(registry, "find-relevant-tools",
                {"query": "calendar slots", "limit": 2}, _make_context_with_memory_query()
            )
        assert search.call_count == 1
        assert search.call_args.kwargs["query"] == "calendar slots"
        assert result.success
        assert result.data["recommended_tools"] == ["calendar-availability", "web-search"]
        assert json.loads(result.model_text) == {
            "recommended_tools": ["skill_calendar-availability", "web-search"],
        }

    @pytest.mark.asyncio
    async def test_advisory_both_reranks_available_candidates_and_excludes_open_breakers(self):
        from unittest.mock import AsyncMock, patch
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.builtin.web_search_tool import WebSearchTool
        from magi.tools.builtin.web_fetch_tool import WebFetchTool
        from magi.tools.builtin.weather_tool import WeatherTool
        from magi.tools.discovery_index import ToolDiscoveryIndex
        from magi.tools.registry import ToolRegistry
        from types import SimpleNamespace

        registry = ToolRegistry()
        for cls in [FindRelevantToolsTool, WebSearchTool, WebFetchTool, WeatherTool]:
            registry.register(cls)
        candidates = [
            {
                "name": name,
                "tool": name,
                "type": "tool",
                "source": "builtin",
                "score": score,
                "reason": "lookup",
            }
            for name, score in [("web-search", 0.99), ("web-fetch", 0.82), ("weather", 0.70)]
        ]
        advisory = AsyncMock(
            return_value=[
                {"tool_name": "web-search", "available": False, "breaker_state": "open"},
                {
                    "tool_name": "weather",
                    "available": True,
                    "success_rate": 0.94,
                    "total_attempts": 9,
                },
            ]
        )
        params = {"query": "weather lookup", "limit": 2}
        with patch.object(ToolDiscoveryIndex, "search", return_value=candidates) as search:
            baseline = await dispatch_registered(registry, "find-relevant-tools",
                params, _make_context_with_memory_query(env_vars={"session_id": "baseline"})
            )
            result = await dispatch_registered(registry, "find-relevant-tools",
                params,
                _make_context_with_memory_query(
                    SimpleNamespace(get_tool_advisory=advisory), env_vars={"session_id": "advised"}
                ),
            )
            opted_out = await dispatch_registered(registry, "find-relevant-tools",
                params, _make_context_with_memory_query(
                    SimpleNamespace(get_tool_advisory=advisory), env_vars={"session_id": "advised"}
                ).model_copy(update={"allow_memory_lookup": False}),
            )
        assert search.call_count == 3
        assert opted_out.data["recommended_tools"] == baseline.data["recommended_tools"]
        assert baseline.success and result.success
        assert baseline.data["recommended_tools"] == ["web-search", "web-fetch"]
        assert result.data["recommended_tools"] == ["weather", "web-fetch"]
        advisory.assert_awaited_once_with(
            tool_names=["web-search", "web-fetch", "weather"]
        )
        winner = result.data["recommendations"][0]
        assert winner["score"] > 0.82
        assert winner["l4_advisory"]["total_attempts"] == 9
        assert json.loads(result.model_text) == {"recommended_tools": ["weather", "web-fetch"]}
        assert "strong historical success" not in winner.get("reason", "")

    @pytest.mark.asyncio
    async def test_requestable_tool_needs_no_finder_grant_and_policy_is_live(self, monkeypatch) -> None:
        from magi.tools.builtin.bash_tool import BashTool
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        from magi.config import get_config
        monkeypatch.setattr(get_config().tools.bash, "enabled", True)
        registry.register(BashTool)
        tool = registry.get_tool("find-relevant-tools")

        assert tool is not None

        params = {"query": "run a shell command to inspect the local project", "limit": 1}
        context = _make_context_with_memory_query(env_vars={"session_id": "permission-check"})
        allowed = await dispatch_registered(registry, "find-relevant-tools", params, context)
        assert allowed.data["recommended_tools"] == ["bash"]
        assert context.permissions == ["authenticated"]
        assert "current_tools" not in {param.name for param in tool.schema.parameters}

        for policy in (
            {"may_request_tool": lambda name: name != "bash"},
            {"execution_preset": "background"},
            {"discovery_exclusions": frozenset({"bash"})},
        ):
            denied = await dispatch_registered(registry, "find-relevant-tools", params, context.model_copy(update=policy))
            if "execution_preset" in policy:
                assert not denied.success and denied.error_code == "POLICY_BLOCKED"
            else:
                assert denied.data["recommended_tools"] == []
        monkeypatch.setattr(get_config().tools.bash, "enabled", False)
        disabled = await dispatch_registered(registry, "find-relevant-tools", params, context)
        assert disabled.data["recommended_tools"] == []

    @pytest.mark.asyncio
    async def test_tool_discovers_readonly_mcp_tool(self) -> None:
        from magi.mcp.tool_adapter import build_adapter_class
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        registry.register(
            build_adapter_class(
                server_id="calendar",
                remote={
                    "name": "list_events",
                    "description": "List calendar events and meeting availability.",
                    "inputSchema": {"type": "object", "properties": {}},
                    "annotations": {"readOnlyHint": True},
                },
                manager=None,
                call_timeout_ms=1000,
                override=None,
            )
        )
        tool = registry.get_tool("find-relevant-tools")

        assert tool is not None
        result = await dispatch_registered(registry, "find-relevant-tools",
            {
                "query": "calendar meeting availability",
                "limit": 1,
            },
            _make_context_with_memory_query(memory_query_port=None),
        )

        assert result.success is True
        assert result.data["recommended_tools"] == ["mcp__calendar__list_events"]
        assert result.data["recommendations"][0]["source"] == "mcp"


    @pytest.mark.asyncio
    async def test_tool_discovery_rechecks_role_on_every_request(self, monkeypatch) -> None:
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.builtin.weather_tool import WeatherTool
        from magi.tools.discovery_index import ToolDiscoveryIndex
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        registry.register(WeatherTool)
        tool = registry.get_tool("find-relevant-tools")
        assert tool is not None

        call_count = 0
        original_search = ToolDiscoveryIndex.search

        def _counting_search(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return original_search(self, **kwargs)

        monkeypatch.setattr(ToolDiscoveryIndex, "search", _counting_search)
        ctx = _make_context_with_memory_query(
            memory_query_port=None,
            env_vars={"session_id": "session-cache"},
        )
        params = {
            "query": "weather forecast for a city",
            "limit": 1,
        }

        first = await dispatch_registered(registry, "find-relevant-tools", params, ctx)
        monkeypatch.setattr(registry.get_tool("weather").get_schema(), "allowed_roles", ["admin"])
        second = await dispatch_registered(registry, "find-relevant-tools", params, ctx)

        assert first.data["recommended_tools"] == ["weather"]
        assert second.data["recommended_tools"] == []
        assert json.loads(second.model_text) == {"recommended_tools": []}
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_tool_discovery_observes_catalog_changes(self, monkeypatch, tmp_path) -> None:
        from magi.skills.schema import SkillMetadata
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.builtin.weather_tool import WeatherTool
        from magi.tools.discovery_index import ToolDiscoveryIndex
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        registry.register(WeatherTool)
        tool = registry.get_tool("find-relevant-tools")
        assert tool is not None

        call_count = 0
        original_search = ToolDiscoveryIndex.search

        def _counting_search(self, **kwargs):
            nonlocal call_count
            call_count += 1
            return original_search(self, **kwargs)

        monkeypatch.setattr(ToolDiscoveryIndex, "search", _counting_search)
        ctx = _make_context_with_memory_query(
            memory_query_port=None,
            env_vars={"session_id": "session-registry-change"},
        )
        params = {
            "query": "weather forecast",
            "limit": 1,
        }

        first = await dispatch_registered(registry, "find-relevant-tools", params, ctx)
        registry.register_skill_index(
            {
                "weather-planning": SkillMetadata(
                    name="weather-planning",
                    description="Plan around weather and forecast constraints.",
                    directory=tmp_path,
                    category="planning",
                    tags=["weather", "forecast"],
                )
            }
        )
        second = await dispatch_registered(registry, "find-relevant-tools", params, ctx)

        assert second.data["discovery_metrics"]["candidate_count"] > first.data["discovery_metrics"]["candidate_count"]
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_discovery_honors_requested_limit_above_two(self, tmp_path) -> None:
        from magi.skills.schema import SkillMetadata
        from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
        from magi.tools.registry import ToolRegistry

        registry = ToolRegistry()
        registry.register(FindRelevantToolsTool)
        names = ["calendar-availability", "calendar-events", "calendar-meetings", "calendar-rooms"]
        registry.register_skill_index({
            name: SkillMetadata(
                name=name, description="Find calendar availability, events, meetings, and rooms.",
                directory=tmp_path, category="calendar", tags=["calendar", "availability"],
            ) for name in names
        })

        result = await dispatch_registered(registry,
            "find-relevant-tools", {"query": "calendar availability", "limit": 4},
            _make_context_with_memory_query(),
        )

        assert result.success is True
        assert result.data["discovery_metrics"]["recommended_count"] == 4

@pytest.mark.asyncio
async def test_finder_exposes_only_current_provider_names(tmp_path):
    from magi.agent.execution.function_calling.tools import build_tools_parameter
    from magi.skills.schema import SkillMetadata
    from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(FindRelevantToolsTool)
    name = "lookup." + "project" * 10
    registry.register_skill_index({
        name: SkillMetadata(name=name, description="Inspect a project", directory=tmp_path),
    })
    result = await dispatch_registered(registry, "find-relevant-tools", {"query": name}, _make_context_with_memory_query())

    assert result.data["recommended_tools"] == [name]
    schema, = build_tools_parameter(registry, [name])
    public_name = schema["function"]["name"]
    assert public_name != name
    assert json.loads(result.model_text) == {"recommended_tools": [public_name]}

@pytest.mark.asyncio
async def test_finder_drops_a_tool_revoked_during_advisory_lookup(monkeypatch):
    from types import SimpleNamespace
    from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
    from magi.tools.builtin.weather_tool import WeatherTool
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(FindRelevantToolsTool)
    registry.register(WeatherTool)

    async def revoke(*, tool_names):
        assert tool_names == ["weather"]
        monkeypatch.setattr(registry.get_tool("weather").get_schema(), "allowed_roles", ["admin"])
        return []

    context = _make_context_with_memory_query(SimpleNamespace(get_tool_advisory=revoke))
    result = await dispatch_registered(registry, "find-relevant-tools", {"query": "weather"}, context)

    assert result.success and result.data["recommended_tools"] == []
    assert json.loads(result.model_text) == {"recommended_tools": []}
