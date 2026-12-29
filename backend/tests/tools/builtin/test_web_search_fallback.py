"""Tests for web-search provider selection: the LLM cannot pick a provider and
the tool falls back deterministically across configured providers."""
from __future__ import annotations

import pytest

from _shared.capability_tools import dispatch_registered, invoke_tool
from magi.tools.builtin.web_search_tool import WebSearchTool
from magi.config.models import AppConfig
from magi.tools.providers.http_errors import ProviderRateLimitError
from magi.core.tool_context import ToolExecutionContext


class _FakeProvider:
    """An offline native transport with configurable availability."""

    def __init__(self, name: str, *, ready: bool = True, behavior=None) -> None:
        self.name = name
        self._ready = ready
        self._behavior = behavior or (lambda params: {"results": [], "result_count": 1})

    def is_ready(self, config) -> bool:
        return self._ready

    async def execute(self, params, config):
        return self._behavior(params)


def _tool(monkeypatch, providers, *, default: str) -> WebSearchTool:
    config = AppConfig()
    config.tools.web_search.default_provider = default
    monkeypatch.setattr("magi.tools.providers.catalog.get_config", lambda: config)
    monkeypatch.setattr("magi.tools.providers.catalog.native_providers", lambda _: tuple(providers))
    return WebSearchTool()


def _ctx() -> ToolExecutionContext:
    return ToolExecutionContext(agent_id="test-agent", workspace=".")


def _raises(_params):
    raise RuntimeError("provider boom")


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize(
    ("dates", "expected_query", "expected_bounds"),
    [
        ({}, "news", None),
        ({"start_date": "2026-01-01"}, "news after:2026-01-01", {"start_date": "2026-01-01"}),
        ({"end_date": "2026-09-05"}, "news before:2026-09-05", {"end_date": "2026-09-05"}),
        (
            {"start_date": "2026-01-01", "end_date": "2026-09-05"},
            "news after:2026-01-01 before:2026-09-05",
            {"start_date": "2026-01-01", "end_date": "2026-09-05"},
        ),
        (
            {"start_date": " 2026-01-01 ", "end_date": " "},
            "news after:2026-01-01",
            {"start_date": "2026-01-01"},
        ),
    ],
)
async def test_date_bounds_reach_providers_and_results(
    monkeypatch, dates, expected_query, expected_bounds, fallback
) -> None:
    requests = []

    def behavior(params):
        requests.append(dict(params))
        if fallback and len(requests) == 1:
            raise RuntimeError("provider unavailable")
        return {"results": [{"title": "Report", "url": "https://example.com"}], "total": 1}

    tool = _tool(monkeypatch,
        [_FakeProvider(name, behavior=behavior) for name in ("brave", "tavily")],
        default="brave",
    )
    result = await invoke_tool(tool, {"query": "news", **dates}, _ctx())

    assert result.success is True
    assert len(requests) == (2 if fallback else 1)
    assert all(request["query"] == expected_query for request in requests)
    assert result.data["query"] == "news"
    assert result.data["executed_query"] == expected_query
    assert result.data.get("date_range_applied") == expected_bounds
    assert result.data["fallback_used"] is fallback


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "dates",
    [
        {"start_date": "2026-13-01"},
        {"end_date": "2026-02-30"},
        {"start_date": "2026/01/01"},
        {"end_date": "invalid"},
        {"start_date": "2026-01-01", "end_date": "invalid"},
        {"start_date": "2026-09-05", "end_date": "2026-01-01"},
    ],
)
async def test_invalid_dates_fail_before_provider_execution(monkeypatch, dates) -> None:

    def unexpected_search(params):
        pytest.fail("Invalid dates must not reach the provider")

    tool = _tool(monkeypatch, [_FakeProvider("brave", behavior=unexpected_search)], default="brave")
    result = await invoke_tool(tool, {"query": "news", **dates}, _ctx())

    assert result.success is False
    assert result.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_date_bounds_keep_cached_queries_distinct(monkeypatch) -> None:
    requests = []

    def behavior(params):
        requests.append(params["query"])
        return {"results": [{"title": params["query"], "url": "https://example.com"}], "total": 1}

    tool = _tool(monkeypatch, [_FakeProvider("brave", behavior=behavior)], default="brave")
    for dates in ({}, {"start_date": "2026-01-01"}, {"end_date": "2026-09-05"}):
        result = await invoke_tool(tool, {"query": "news", **dates}, _ctx())
        cached = await invoke_tool(tool, {"query": "news", **dates}, _ctx())
        assert result.success is True
        assert cached.success is True
        assert cached.data["cached"] is True
        assert cached.data["results"] == result.data["results"]
        assert cached.data.get("date_range_applied") == (dates or None)
    assert requests == ["news", "news after:2026-01-01", "news before:2026-09-05"]


@pytest.mark.asyncio
async def test_falls_back_when_default_fails(monkeypatch) -> None:
    tool = _tool(monkeypatch,
        [_FakeProvider("brave", behavior=_raises), _FakeProvider("tavily")],
        default="brave",
    )
    result = await invoke_tool(tool, {"query": "hello"}, _ctx())
    assert result.success is True
    assert result.data["actual_provider"] == "tavily"
    assert result.data["fallback_used"] is True
    assert result.data["fallback_from"] == ["brave"]


@pytest.mark.asyncio
async def test_ignores_caller_supplied_provider(monkeypatch) -> None:
    tool = _tool(monkeypatch,
        [_FakeProvider("brave"), _FakeProvider("duckduckgo")],
        default="brave",
    )
    assert "provider" not in {param.name for param in tool.schema.parameters}
    # Even if a stray 'provider' arg sneaks in, it must be ignored: default wins.
    result = await invoke_tool(tool, {"query": "hello", "provider": "duckduckgo"}, _ctx())
    assert result.success is True
    assert result.data["actual_provider"] == "brave"

    assert result.data["fallback_used"] is False


@pytest.mark.asyncio
async def test_registry_search_failure_attempts_each_provider_once(monkeypatch):
    from magi.tools.registry import ToolRegistry

    requests = []

    def failure(name):
        def execute(parameters):
            requests.append((name, parameters["query"]))
            raise RuntimeError("Provider unavailable")

        return execute

    tool = _tool(monkeypatch,
        [_FakeProvider(name, behavior=failure(name)) for name in ["brave", "duckduckgo"]],
        default="brave",
    )
    registry = ToolRegistry()
    registry.register(WebSearchTool, tool_instance=tool)
    result = await dispatch_registered(registry, "web-search", {"query": "hello"}, _ctx())
    assert result.success is False
    assert result.data["terminal"] is True
    assert result.data["attempted_providers"] == ["brave", "duckduckgo"]
    assert requests == [("brave", "hello"), ("duckduckgo", "hello")]


@pytest.mark.asyncio
async def test_brave_rate_limit_defers_shared_gate_and_falls_back(monkeypatch) -> None:
    limiter_events: list[tuple[str, str, float | None]] = []

    class _Limiter:
        async def wait(self, provider_name: str) -> None:
            limiter_events.append(("wait", provider_name, None))

        def defer(self, provider_name: str, retry_after_seconds: float | None) -> None:
            limiter_events.append(("defer", provider_name, retry_after_seconds))

    def rate_limited(_params):
        raise ProviderRateLimitError("slow down", retry_after_seconds=4.0)

    monkeypatch.setattr(
        "magi.tools.providers.dispatch.get_web_search_rate_limiter",
        lambda: _Limiter(),
    )
    tool = _tool(monkeypatch,
        [
            _FakeProvider("brave", behavior=rate_limited),
            _FakeProvider("tavily"),
        ],
        default="brave",
    )

    result = await invoke_tool(tool, {"query": "hello"}, _ctx())

    assert result.success is True
    assert result.data["actual_provider"] == "tavily"
    assert limiter_events == [
        ("wait", "brave", None),
        ("defer", "brave", 4.0),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure,error_code,retryable", [
    (TimeoutError("timed out"), "TIMEOUT", True),
    (ProviderRateLimitError("slow down", retry_after_seconds=4.0), "RATE_LIMITED", True),
    (ValueError("invalid credentials"), "PROVIDER_ERROR", False),
])
async def test_search_preserves_transient_failure_and_allows_same_query_retry(
    monkeypatch, failure, error_code: str, retryable: bool,
) -> None:
    requests = []

    def behavior(params):
        requests.append(params["query"])
        if len(requests) == 1:
            raise failure
        return {"results": [{"title": "Report", "url": "https://example.org"}], "total": 1}

    tool = _tool(monkeypatch, [_FakeProvider("tavily", behavior=behavior)], default="tavily")
    result = await invoke_tool(tool, {"query": "news"}, _ctx())

    assert result.success is False
    assert result.error_code == error_code
    assert result.data["retryable"] is retryable
    assert result.data["terminal"] is not retryable
    if error_code == "RATE_LIMITED":
        assert result.data["retry_after_seconds"] == 4.0
    if retryable:
        recovered = await invoke_tool(tool, {"query": "news"}, _ctx())
        assert recovered.success is True
        assert requests == ["news", "news"]


@pytest.mark.asyncio
async def test_permanent_fallback_failure_does_not_hide_retryable_provider(monkeypatch) -> None:

    def timeout(_params):
        raise TimeoutError("timed out")

    def invalid_config(_params):
        raise ValueError("invalid credentials")

    tool = _tool(monkeypatch, [
        _FakeProvider("tavily", behavior=timeout),
        _FakeProvider("searxng", behavior=invalid_config),
    ], default="tavily")
    result = await invoke_tool(tool, {"query": "news"}, _ctx())

    assert result.error_code == "TIMEOUT"
    assert result.data["retryable"] is True
    assert [attempt["error_code"] for attempt in result.data["attempts"]] == ["TIMEOUT", "INVALID_CONFIG"]
