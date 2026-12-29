"""Unit tests for MemoryQueryTool."""

import pytest
from unittest.mock import AsyncMock, MagicMock

from _shared.capability_tools import invoke_tool
from magi.core.tool_capabilities import ToolCapabilities
from _shared.personal_retrieval import personal_port


def _make_fake_mq(fake_service=None):
    """Build a fake MemoryQueryPort backed by an optional fake_service."""
    if fake_service is None:
        fake_service = MagicMock(name="retrieval_service")

    async def _query(req):
        return await fake_service.query(req)

    mq = MagicMock(name="memory_query_port")
    mq.build_query.side_effect = lambda **kwargs: _real_build_query(**kwargs)
    mq.query = AsyncMock(side_effect=_query)
    mq.get_canonical_names = AsyncMock(return_value={})
    mq.project_historical_recall.side_effect = _real_project
    # Expose service for assertions
    mq._fake_service = fake_service
    return mq


def _real_build_query(**kwargs):
    from magi.memory.hybrid_retrieval import build_query

    return build_query(**kwargs)


def _real_project(**kwargs):
    from magi.memory.retrieval_projection import project_historical_recall

    return project_historical_recall(**kwargs)


def _make_context(fake_mq=None, **kwargs):
    from magi.core.tool_context import ToolExecutionContext

    caps = ToolCapabilities(memory_query=fake_mq, personal_retrieval=personal_port(fake_mq))
    return ToolExecutionContext(agent_id="test", capabilities=caps, **kwargs)


class TestMemoryQueryTool:
    """Tests for MemoryQueryTool."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("params", [{"page_offset": 20}, {"archive_cursor": "a" * 32},
                                        {"read_event_id": "returned-event", "read_offset": 6000}])
    async def test_continuation_parameters_reach_the_scoped_request(self, params):
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool
        from magi.memory.hybrid_retrieval.models import RetrievalPayload

        mq = _make_fake_mq()
        mq._fake_service.query = AsyncMock(return_value=RetrievalPayload())
        context = _make_context(mq, env_vars={"user_id": "owner"})
        result = await invoke_tool(MemoryQueryTool(), {"query": "original question", **params}, context)
        assert result.success, result.error
        request = mq.query.await_args.args[0]
        assert request.user_id == "owner"
        for key, value in params.items():
            assert getattr(request, key) == value


    @pytest.mark.asyncio
    @pytest.mark.parametrize("provider", ["anthropic", "openai"])
    async def test_exported_schema_exposes_only_supported_optional_filters(self, provider):
        from _shared.provider_tools import provider_tools
        from magi.tools.registry import ToolRegistry
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool

        registry = ToolRegistry()
        registry.register(MemoryQueryTool)
        item, = await provider_tools(registry, ["memory_query"], provider=provider)
        if provider == "anthropic":
            assert item["name"] == "memory_query"
            schema = item["input_schema"]
        else:
            assert item["function"]["name"] == "memory_query"
            schema = item["function"]["parameters"]
        assert schema["required"] == ["query"]
        props = schema["properties"]
        # Keep the essential prompt instruction at the exported tool boundary.
        assert "verbatim" in props["query"]["description"].lower()
        assert {key: value["type"] for key, value in props.items()} == {
            "query": "string",
            "source_scope": "object",
            "retrieval_policy": "string",
            "time_range": "object",
            "query_mode": "string",
            "summary_categories": "array",
            "limit": "integer",
            "page_offset": "integer",
            "archive_cursor": "string",
            "read_event_id": "string",
            "read_offset": "integer",
        }
        assert "conversation_context" not in props
        assert props["summary_categories"]["items"] == {"type": "string"}
        assert set(props["query_mode"]["enum"]) == {
            "exact_fact",
            "current_state",
            "episode_recall",
            "experience_recall",
            "cross_session",
            "temporal_compare",
            "summary",
            "activity_summary",
            "strategy",
        }

    def test_summary_categories_follow_plugin_lifecycle_without_mutating_registration(self, monkeypatch):
        from types import SimpleNamespace

        from magi.agent.execution.function_calling import FunctionCallingOrchestrator
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool
        from magi.tools.registry import ToolRegistry

        profiles = []
        service = SimpleNamespace(iter_merged_summary_profiles=lambda: profiles)
        monkeypatch.setattr("magi.tools.catalog_context.resolve_plugin_projection_service", lambda: service)
        registry = ToolRegistry()
        registry.register(MemoryQueryTool)
        registration = registry.get_tool("memory_query").get_schema()
        runtime = FunctionCallingOrchestrator(tool_registry=registry)
        for categories in ([], ["browser_activity", "browser_activity"], ["media_listening"], []):
            profiles[:] = [SimpleNamespace(summary_category=name) for name in categories]
            item, = runtime._build_tools_parameter(["memory_query"])
            description = item["function"]["parameters"]["properties"]["summary_categories"]["description"]
            for name in ("browser_activity", "media_listening"):
                assert description.count(name) == int(name in categories)
            assert ("No category profiles" in description) == (not categories)
            assert registry.get_tool("memory_query").get_schema() is registration


    @pytest.mark.asyncio
    async def test_tool_execution(self):
        """Should execute query and return projected recall plus debug payloads."""
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool

        fake_service = MagicMock(name="retrieval_service")
        fake_service.query = AsyncMock(
            return_value=MagicMock(
                l0_workbench=[
                    {
                        "session": {"session_id": "session-1"},
                        "attention_items": [
                            {
                                "kind": "focus",
                                "summary": "The user is asking about weather preferences.",
                                "status": "active",
                            }
                        ],
                    }
                ],
                l1_events=[],
                l2_entity_cards=[],
                l2_relationships=[
                    {
                        "triple_id": "triple-1",
                        "subject_id": "user:local_user",
                        "predicate": "DISLIKES",
                        "object_id": "weather_state:humid",
                        "confidence": 0.97,
                        "status": "active",
                    }
                ],
                l2_assertions=[],
                l3_reflections=[],
                l4_procedures=[],
                trace={"query_mode": "exact_fact", "primary_count": 1},
            )
        )
        fake_mq = _make_fake_mq(fake_service)
        fake_mq.get_canonical_names = AsyncMock(return_value={"weather_state:humid": "潮湿天气"})
        tool = MemoryQueryTool()
        context = _make_context(fake_mq=fake_mq, task_id="test-task", env_vars={"user_id": "local_user"})

        result = await invoke_tool(tool, {"query": "test query", "query_mode": "exact_fact"}, context)

        assert result.success is True
        assert result.data["recall"]["summary"] == "你讨厌潮湿天气。"
        assert (
            result.data["recall"]["findings"][0]["statement"]
            == "local_user DISLIKES 潮湿天气"
        )
        fake_mq.get_canonical_names.assert_awaited_once_with(
            {"user:local_user", "weather_state:humid"}
        )
        assert result.data["debug"]["retrieval_trace"]["query_mode"] == "exact_fact"
        request = fake_mq.query.await_args.args[0]
        assert request.query_mode == "exact_fact"

    @pytest.mark.asyncio
    async def test_tool_execution_uses_context_user_and_session(self):
        """Should inherit runtime user but not implicitly bind the chat session."""
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool

        fake_service = MagicMock(name="retrieval_service")
        fake_service.query = AsyncMock(
            return_value=MagicMock(
                l0_workbench=[],
                l1_events=[],
                l2_entity_cards=[],
                l2_relationships=[],
                l2_assertions=[],
                l3_reflections=[],
                l4_procedures=[],
                trace={"query_mode": "exact_fact"},
            )
        )
        fake_mq = _make_fake_mq(fake_service)
        tool = MemoryQueryTool()
        context = _make_context(
            fake_mq=fake_mq,
            env_vars={"user_id": "local_user", "session_id": "session-123"},
        )

        result = await invoke_tool(tool,
            {"query": "我喜欢什么天气", "query_mode": "exact_fact"}, context
        )

        assert result.success is True
        request = fake_mq.query.await_args.args[0]
        assert request.user_id == "local_user"
        assert request.session_id is None

    @pytest.mark.asyncio
    async def test_tool_execution_passes_context_signals_and_as_of_time(self):
        """Trusted local signals and point-in-time intent must reach retrieval."""
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool

        fake_service = MagicMock(name="retrieval_service")
        fake_service.query = AsyncMock(
            return_value=MagicMock(
                l0_workbench=[],
                l1_events=[],
                l2_entity_cards=[],
                l2_relationships=[],
                l2_assertions=[],
                l3_reflections=[],
                l4_procedures=[],
                trace={"query_mode": "exact_fact"},
            )
        )
        fake_mq = _make_fake_mq(fake_service)
        tool = MemoryQueryTool()

        result = await invoke_tool(tool,
            {
                "query": "当时在 Magi 项目里我住在哪里",
                "query_mode": "exact_fact",
                "time_range": {"as_of": 1234.0},
            },
            _make_context(
                fake_mq=fake_mq,
                workspace="/tmp/magi",
                env_vars={
                    "user_id": "u1",
                    "current_user_text": "当时在 Magi 项目里我住在哪里",
                    "intent": "coding",
                    "memory_context_workspace": "/tmp/magi",
                },
            ),
        )

        assert result.success is True
        request = fake_mq.query.await_args.args[0]
        assert request.time_range == {"as_of": 1234.0}
        assert request.context_scope == {}
        assert request.context_signals.workspace_path == "/tmp/magi"
        assert request.context_signals.user_text == "当时在 Magi 项目里我住在哪里"
        assert request.context_signals.task_category == "coding"

    @pytest.mark.asyncio
    async def test_tool_execution_does_not_treat_fallback_workspace_as_memory_context(
        self,
    ):
        """A tool execution fallback directory is not a trusted chat project."""
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool
        from magi.memory.hybrid_retrieval.models import RetrievalPayload

        fake_service = MagicMock(name="retrieval_service")
        fake_service.query = AsyncMock(return_value=RetrievalPayload())
        fake_mq = _make_fake_mq(fake_service)

        result = await invoke_tool(MemoryQueryTool(),
            {"query": "what did we decide?"},
            _make_context(
                fake_mq=fake_mq,
                workspace="/tmp/fallback-cwd",
                env_vars={"user_id": "u1"},
            ),
        )

        assert result.success is True
        request = fake_mq.query.await_args.args[0]
        assert request.context_signals.workspace_path is None

    @pytest.mark.asyncio
    async def test_tool_rejects_unadvertised_session_override(self):
        """A query must not override the caller scope."""
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool

        fake_service = MagicMock(name="retrieval_service")
        fake_service.query = AsyncMock(
            return_value=MagicMock(
                l0_workbench=[],
                l1_events=[],
                l2_entity_cards=[],
                l2_relationships=[],
                l2_assertions=[],
                l3_reflections=[],
                l4_procedures=[],
                trace={"query_mode": "exact_fact"},
            )
        )
        fake_mq = _make_fake_mq(fake_service)
        tool = MemoryQueryTool()
        context = _make_context(
            fake_mq=fake_mq,
            env_vars={"user_id": "local_user", "session_id": "session-ignored"},
        )

        result = await invoke_tool(tool,
            {
                "query": "这一轮我刚刚说了什么",
                "query_mode": "episode_recall",
                "session_id": "session-explicit",
            },
            context,
        )

        assert not result.success and result.error_code == "INVALID_PARAMETERS"
        fake_mq.query.assert_not_awaited()


    @pytest.mark.asyncio
    async def test_tool_returns_error_when_memory_query_port_unavailable(self):
        """Should return an error result when memory_query capability is not wired."""
        from magi.tools.builtin.memory_query_tool import MemoryQueryTool
        from magi.core.tool_context import ToolExecutionContext

        tool = MemoryQueryTool()
        # context with no capabilities
        context = ToolExecutionContext(agent_id="test")

        result = await invoke_tool(tool, {"query": "test"}, context)
        assert result.success is False
        assert "memory_query" in result.error


@pytest.mark.asyncio
async def test_lookup_is_single_use_and_cannot_change_authority_or_selectors(monkeypatch):
    from types import SimpleNamespace

    from magi_plugin_sdk.runtime import InvocationIdentity
    from magi.core.recall_dialogue import ConversationTurn
    from magi.core.tool_context import ToolExecutionContext
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    lookup = AsyncMock(return_value={"recall": {}})
    host = ToolExecutionContext(
        agent_id="chat",
        invocation=InvocationIdentity(
            principal_id="owner", session_id="active", trigger="model",
            invocation_id="test", plugin_id="core-tools", connection_id="core",
        ),
        capabilities=ToolCapabilities(
            memory_query=SimpleNamespace(build_query=SimpleNamespace),
            personal_retrieval=SimpleNamespace(retrieve=lookup),
        ),
        env_vars={"user_id": "other", "current_user_text": "current question"},
        recall_dialogue=(ConversationTurn("user", "private anchor", 1.0),),
    )
    assert "private anchor" not in host.model_dump_json() and "private anchor" not in repr(host)
    observed = []
    perform = MemoryQueryTool.perform

    async def inspect(self, parameters, context):
        observed.append(context)
        parameters["source_scope"]["account"] = "other"
        parameters["retrieval_policy"] = "verify_source"
        return await perform(self, parameters, context)

    monkeypatch.setattr(MemoryQueryTool, "perform", inspect)
    result = await invoke_tool(
        MemoryQueryTool(),
        {"query": "question", "source_scope": {"account": "work"}, "retrieval_policy": "memory_only"},
        host,
    )
    assert result.success
    sdk_context, = observed
    assert not sdk_context.env_vars and not hasattr(sdk_context, "recall_dialogue")
    assert not hasattr(sdk_context, "capabilities")
    request, = lookup.await_args.args
    assert request.user_id == "owner" and request.session_id is None
    assert request.exclude_user_text == "current question"
    assert request.conversation_context == list(host.recall_dialogue)
    assert lookup.await_args.kwargs == {
        "context": host, "source_scope": {"account": "work"}, "retrieval_policy": "memory_only",
    }
    with pytest.raises(PermissionError):
        await sdk_context.services.lookup()
    lookup.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"summary_categories": [False]},
    {"source_scope": {"session_id": "other"}},
    {"source_scope": {"object_id": "one", "thread_id": "two"}},
])
async def test_memory_query_rejects_invalid_filters_before_host_access(params):
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    mq = _make_fake_mq()
    result = await invoke_tool(
        MemoryQueryTool(), {"query": "question", **params}, _make_context(mq, env_vars={"user_id": "u1"}),
    )
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
    mq.build_query.assert_not_called()
