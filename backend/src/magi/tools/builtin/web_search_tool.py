"""Web search with explicit date bounds and an ordered provider selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from magi_plugin_sdk.capability_tools import ProviderPlan
from magi_plugin_sdk.tools import ParameterType, ToolErrorCode, ToolParameter, ToolResult, ToolSchema

from ._provider_cache import CachedProviderTool


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """Keep the literal query distinct from optional provider date hints."""

    text: str
    executed: str
    limit: int
    bounds: dict[str, str]

    @classmethod
    def parse(cls, parameters: dict[str, Any]) -> SearchQuery | ToolResult:
        text = parameters["query"]
        if not text.strip():
            return ToolResult(success=False, error="Provide a search query.", error_code=ToolErrorCode.MISSING_QUERY.value)
        bounds: dict[str, str] = {}
        terms = [text]
        for field, keyword in (("start_date", "after"), ("end_date", "before")):
            raw = parameters.get(field, "").strip()
            if not raw:
                continue
            try:
                value = date.fromisoformat(raw).isoformat()
                if value != raw:
                    raise ValueError("Expected YYYY-MM-DD")
            except ValueError:
                return ToolResult(
                    success=False, error=f"Use YYYY-MM-DD for {field}.",
                    error_code=ToolErrorCode.INVALID_PARAMETERS.value,
                )
            bounds[field] = value
            terms.append(f"{keyword}:{value}")
        if len(bounds) == 2 and bounds["start_date"] > bounds["end_date"]:
            return ToolResult(
                success=False, error="The start date must not follow the end date.",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        return cls(text, " ".join(terms), parameters.get("num_results", 10), bounds)


def _web_search_parameters() -> list[ToolParameter]:
    return [
        ToolParameter(
            name="query",
            type=ParameterType.STRING,
            description="The search query",
            required=True,
        ),
        ToolParameter(
            name="num_results",
            type=ParameterType.INTEGER,
            description="Number of results to return",
            required=False,
            default=10,
            min_value=1,
            max_value=50,
        ),
        ToolParameter(
            name="start_date",
            type=ParameterType.STRING,
            description=(
                "Optional start date in YYYY-MM-DD format. May be used alone or "
                "with end_date; omit for no lower date bound."
            ),
            required=False,
        ),
        ToolParameter(
            name="end_date",
            type=ParameterType.STRING,
            description=(
                "Optional end date in YYYY-MM-DD format. May be used alone or "
                "with start_date; omit for no upper date bound. "
                "When both dates are provided, end_date must be on or after start_date."
            ),
            required=False,
        ),
    ]


def _web_search_examples() -> list[dict[str, Any]]:
    return [
        {
            "input": {"query": "latest AI news"},
            "output": "Returns search results",
        },
        {
            "input": {"query": "OpenAI release notes", "num_results": 5},
            "output": "Returns search results using the configured default provider",
        },
        {
            "input": {"query": "company leadership announcement", "start_date": "2026-01-01"},
            "output": "Searches with a start date and no upper date bound",
        },
    ]


def _web_search_metadata() -> dict[str, Any]:
    return {
        "search_terms": ["网络检索", "上网", "公开网页", "新闻资讯"],
        "task_intents": ["research_external"],
        "domains": ["web"],
        "operations": ["discover"],
        "query_shapes": ["topic_query", "time_bounded_query"],
        "tool_hint": "Use first for broad web discovery and source collection; follow with web-fetch only when article details or verification are needed.",
    }


class WebSearchTool(CachedProviderTool):
    """Search once through each eligible provider until the first usable result."""

    def _init_schema(self) -> None:
        """Initialize Schema"""
        self.schema = ToolSchema(
            name="web-search",
            description=(
                "Search the web for information. The provider is chosen by the "
                "system from the user's configuration — you cannot and need not "
                "select one. The configured default provider is used first, with "
                "automatic fallback to other configured providers if it fails.\n"
                "Configure provider settings via system-settings tool "
                "(for example: tool.web-search.providers.brave.api_key)."
            ),
            category="web",
            version="1.1.0",
            author="Magi Team",
            parameters=_web_search_parameters(),
            examples=_web_search_examples(),
            timeout=30,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["web", "search", "information"],
            metadata=_web_search_metadata(),
        )

    async def resolve(self, parameters: dict[str, Any], plan: ProviderPlan) -> ToolResult:
        attempts: list[dict[str, Any]] = []
        challenge: ToolResult | None = None
        for candidate in plan.attempts:
            result = await candidate.execute()
            if result.error_code == ToolErrorCode.POLICY_BLOCKED.value:
                return result
            if result.success and isinstance(result.data, dict) and isinstance(result.data.get("results"), list):
                result.data.update(
                    requested_provider=plan.primary, actual_provider=candidate.name,
                    fallback_used=plan.primary != candidate.name,
                )
                if attempts:
                    result.data["fallback_from"] = [item["provider"] for item in attempts]
                return result
            attempt = {"provider": candidate.name, "error_code": result.error_code or ToolErrorCode.PROVIDER_ERROR.value}
            if isinstance(result.data, dict) and result.data.get("retry_after_seconds") is not None:
                attempt["retry_after_seconds"] = result.data["retry_after_seconds"]
            attempts.append(attempt)
            if result.error_code == ToolErrorCode.PROVIDER_CHALLENGE.value:
                challenge = result
        if challenge is not None:
            challenge.data = {
                **(challenge.data or {}), "attempts": attempts, "requested_provider": plan.primary,
                "attempted_providers": [item["provider"] for item in attempts],
            }
            return challenge
        codes = {item["error_code"] for item in attempts}
        transient = next((code for code in (ToolErrorCode.RATE_LIMITED.value, ToolErrorCode.TIMEOUT.value)
                          if code in codes), None)
        delays = [item["retry_after_seconds"] for item in attempts if "retry_after_seconds" in item]
        return ToolResult(
            success=False, error_code=transient or ToolErrorCode.PROVIDER_ERROR.value,
            error="All available search providers failed.",
            data={
                "retryable": bool(transient), "terminal": transient is None, "query": parameters["query"],
                "requested_provider": plan.primary, "attempts": attempts,
                "attempted_providers": [item["provider"] for item in attempts],
                **({"retry_after_seconds": max(delays)} if delays else {}),
            },
        )
