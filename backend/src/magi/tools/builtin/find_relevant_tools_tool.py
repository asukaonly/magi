"""Bounded tool-discovery helper for execution-time tool expansion."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict

from ..discovery_index import ToolDiscoveryIndex
from ..tool_advisory_reranker import ToolAdvisoryReranker
from ..schema import (
    ParameterType,
    Tool,
    ToolExecutionContext,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from ..registry import ToolRegistry
from ..system_tools import STATE_MANAGED_TOOLS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _DiscoveryRequest:
    query: str
    limit: int


@dataclass(frozen=True)
class _DiscoveryResult:
    indexed_recommendations: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    filtered_tool_count: int


class FindRelevantToolsTool(Tool):
    """Suggest a small number of additional tools for the current turn."""

    _EXCLUDED_TOOL_NAMES = {
        "find-relevant-tools", "get-capabilities", "todo_write", *STATE_MANAGED_TOOLS
    }
    _TOOL_CANDIDATE_MULTIPLIER = 3
    _MIN_TOOL_CANDIDATES = 4
    _tool_registry_ref: ToolRegistry

    def __init__(self) -> None:
        self._advisory_reranker = ToolAdvisoryReranker()
        super().__init__()

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="find-relevant-tools",
            description=(
                "Find additional tools or skills when the current tool set lacks a needed capability "
                "for the next grounded step. Query one focused capability gap at a time (domain/action/object "
                "plus known concrete facts) to find requestable tools. Each call still requires authorization. "
                "Use newly recommended tools only when they directly close that gap."
            ),
            category="system",
            version="1.0.0",
            author="Magi Team",
            parameters=[
                ToolParameter(
                    name="query",
                    type=ParameterType.STRING,
                    description=(
                        "Describe one focused missing capability, including the domain/action/object and concrete facts "
                        "discovered so far. Do not pass the whole user request."
                    ),
                    required=True,
                ),
                ToolParameter(
                    name="limit",
                    type=ParameterType.INTEGER,
                    description="Maximum number of additional tools or skills to recommend.",
                    required=False,
                    default=2,
                    min_value=1,
                ),
            ],
            examples=[
                {
                    "input": {
                        "query": "Need historical weather for Hangzhou on 2025-05-01 after recovering the trip date from memory.",
                        "limit": 1,
                    },
                    "output": "Returns the weather tool as the best next addition.",
                }
            ],
            timeout=10,
            retry_on_failure=False,
            dangerous=False,
            effect_replay_policy="read_only",
            tags=["system", "discovery", "tooling"],
            metadata={
                "task_intents": ["expand_toolset", "recover_execution_path"],
                "domains": ["tooling"],
                "operations": ["discover", "narrow"],
                "cost": "cheap",
                "tool_hint": "Use only when the current tool set is missing a needed capability for the next step.",
            },
        )

    async def execute(
        self,
        parameters: Dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        request = self._build_request(parameters)
        discovery = await self._discover(
            registry=self._tool_registry_ref,
            request=request,
            context=context,
        )
        payload = self._build_payload(request, discovery)

        return ToolResult(success=True, data=payload)

    def _build_request(self, parameters: Dict[str, Any]) -> _DiscoveryRequest:
        query = str(parameters.get("query") or "").strip()
        limit = int(parameters.get("limit") or 2)
        return _DiscoveryRequest(
            query=query,
            limit=max(1, limit),
        )

    async def _discover(
        self,
        *,
        registry: ToolRegistry,
        request: _DiscoveryRequest,
        context: ToolExecutionContext,
    ) -> _DiscoveryResult:
        discovery_index = ToolDiscoveryIndex.from_registry(
            registry,
            enabled_features=context.enabled_features,
        )
        candidate_limit = max(
            request.limit * self._TOOL_CANDIDATE_MULTIPLIER,
            self._MIN_TOOL_CANDIDATES,
        )
        indexed_recommendations = discovery_index.search(
            query=request.query,
            limit=candidate_limit,
            include_names=registry.requestable_names(context),
            excluded_names=self._EXCLUDED_TOOL_NAMES | context.discovery_exclusions,
        )
        tool_recommendations = self._recommendations_by_type(
            indexed_recommendations,
            item_type="tool",
        )
        raw_tool_count = len(tool_recommendations)
        tool_recommendations = await self._rerank_tool_recommendations(
            recommendations=tool_recommendations,
            query=request.query,
            context=context,
        )
        skill_recommendations = self._recommendations_by_type(
            indexed_recommendations,
            item_type="skill",
        )

        recommendations = self._rank_recommendations(
            [*tool_recommendations, *skill_recommendations]
        )[: request.limit]
        return _DiscoveryResult(
            indexed_recommendations=indexed_recommendations,
            recommendations=recommendations,
            filtered_tool_count=raw_tool_count - len(tool_recommendations),
        )

    @staticmethod
    def _recommendations_by_type(
        recommendations: list[dict[str, Any]],
        *,
        item_type: str,
    ) -> list[dict[str, Any]]:
        return [item for item in recommendations if item.get("type") == item_type]

    def _build_payload(
        self,
        request: _DiscoveryRequest,
        discovery: _DiscoveryResult,
    ) -> dict[str, Any]:
        recommended_names = self._recommended_names(discovery.recommendations)
        discovery_metrics = self._build_discovery_metrics(
            indexed_recommendations=discovery.indexed_recommendations,
            recommendations=discovery.recommendations,
            filtered_tool_count=discovery.filtered_tool_count,
        )
        return {
            "query": request.query,
            "recommendations": discovery.recommendations,
            "recommended_tools": recommended_names,
            "tool_expansion": self._expansion_payload(recommended_names),
            "discovery_metrics": discovery_metrics,
        }

    @staticmethod
    def _recommended_names(recommendations: list[dict[str, Any]]) -> list[str]:
        return [
            name
            for name in (str(item.get("name") or "").strip() for item in recommendations)
            if name
        ]

    @staticmethod
    def _expansion_payload(recommended_names: list[str]) -> dict[str, Any]:
        return {
            "append_tools": recommended_names,
            "reason": (
                "Recommended additional tools for the missing next-step capability. "
                "Use only admitted schemas. Permission is checked at invocation."
                if recommended_names
                else "No additional tools were confidently recommended."
            ),
        }

    async def _rerank_tool_recommendations(
        self,
        *,
        recommendations: list[dict[str, Any]],
        query: str,
        context: ToolExecutionContext,
    ) -> list[dict[str, Any]]:
        if not recommendations:
            return []

        if not context.allow_memory_lookup or context.capabilities is None:
            return recommendations
        memory = context.capabilities.memory_query
        if memory is None:
            return recommendations

        tool_names = [str(item.get("name") or "").strip() for item in recommendations]
        tool_names = [name for name in tool_names if name]
        if not tool_names:
            return recommendations

        try:
            advisory_rows = await memory.get_tool_advisory(
                tool_names=tool_names, task_context=query
            )
        except Exception as exc:
            logger.debug("Failed to fetch L4 tool advisory for discovery: %s", exc)
            return recommendations

        return self._advisory_reranker.rerank_recommendations(
            recommendations=recommendations,
            advisories=list(advisory_rows),
        )

    @staticmethod
    def _rank_recommendations(recommendations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        indexed: list[tuple[float, int, dict[str, Any]]] = []
        for index, item in enumerate(recommendations):
            indexed.append((float(item.get("score") or 0.0), index, item))
        indexed.sort(key=lambda row: (-row[0], row[1]))
        return [item for _, _, item in indexed]

    @staticmethod
    def _build_discovery_metrics(
        *,
        indexed_recommendations: list[dict[str, Any]],
        recommendations: list[dict[str, Any]],
        filtered_tool_count: int,
    ) -> dict[str, Any]:
        return {
            "candidate_count": len(indexed_recommendations),
            "candidate_source_counts": _count_by_field(indexed_recommendations, "source"),
            "candidate_type_counts": _count_by_field(indexed_recommendations, "type"),
            "recommended_count": len(recommendations),
            "recommended_source_counts": _count_by_field(recommendations, "source"),
            "recommended_type_counts": _count_by_field(recommendations, "type"),
            "filtered_tool_count": max(0, int(filtered_tool_count)),
        }


def _count_by_field(items: list[dict[str, Any]], field_name: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = str(item.get(field_name) or "unknown").strip() or "unknown"
        counts[value] = counts.get(value, 0) + 1
    return counts


__all__ = ["FindRelevantToolsTool"]
