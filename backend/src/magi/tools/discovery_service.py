"""Search and filter the live registry without exporting its authority."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityListing, DiscoveryResult

from magi.core.tool_context import ToolExecutionContext
from .discovery_index import ToolDiscoveryIndex
from .registry_index import skill_tool_name
from .system_tools import STATE_MANAGED_TOOLS
from .tool_advisory_reranker import ToolAdvisoryReranker

if TYPE_CHECKING:
    from .registry import ToolRegistry

logger = logging.getLogger(__name__)


class DiscoveryService:
    """Rank only requestable capabilities and recheck after consulting memory."""

    _EXCLUDED_TOOL_NAMES = {
        "find-relevant-tools", "get-capabilities", "todo_write", *STATE_MANAGED_TOOLS
    }
    _TOOL_CANDIDATE_MULTIPLIER = 3
    _MIN_TOOL_CANDIDATES = 4

    async def search(
        self, registry: ToolRegistry, context: ToolExecutionContext, query: str, limit: int,
    ) -> DiscoveryResult:
        discovery_index = ToolDiscoveryIndex.from_registry(
            registry,
            enabled_features=context.enabled_features,
        )
        candidate_limit = max(
            limit * self._TOOL_CANDIDATE_MULTIPLIER,
            self._MIN_TOOL_CANDIDATES,
        )
        indexed_recommendations = discovery_index.search(
            query=query,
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
            context=context,
        )
        skill_recommendations = self._recommendations_by_type(
            indexed_recommendations,
            item_type="skill",
        )

        # Advisory lookup can suspend while the registry or permissions change.
        requestable = registry.requestable_names(context)
        recommendations = self._rank_recommendations([
            item for item in (*tool_recommendations, *skill_recommendations) if item["name"] in requestable
        ])[: limit]
        return DiscoveryResult(
            recommendations=tuple(recommendations),
            exported_names=tuple(
                registry.exported_tool_name(item["name"])
                for item in recommendations
            ),
            metrics=self._build_discovery_metrics(
                indexed_recommendations=indexed_recommendations,
                recommendations=recommendations,
                filtered_tool_count=raw_tool_count - len(tool_recommendations),
            ),
        )

    @staticmethod
    def _recommendations_by_type(
        recommendations: list[dict[str, Any]],
        *,
        item_type: str,
    ) -> list[dict[str, Any]]:
        return [item for item in recommendations if item.get("type") == item_type]

    async def _rerank_tool_recommendations(
        self,
        *,
        recommendations: list[dict[str, Any]],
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
            advisory_rows = await memory.get_tool_advisory(tool_names=tool_names)
        except Exception as exc:
            logger.debug("Failed to fetch L4 tool advisory for discovery: %s", exc)
            return recommendations

        return ToolAdvisoryReranker().rerank_recommendations(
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


def list_capabilities(
    registry: ToolRegistry, context: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityListing:
    """Expose a detached inventory of currently requestable entries."""
    from copy import deepcopy

    filter_type = parameters.get("filter_type", "all")
    category = parameters.get("category")
    tools_list: list[dict[str, Any]] = []
    skills_list: list[dict[str, Any]] = []
    requestable = registry.requestable_names(context)

    if filter_type in ["all", "tools"]:
        tool_names = registry.list_tools(category=category)
        for name in tool_names:
            if name not in requestable:
                continue
            info = registry.get_tool_info(name)
            if info:
                tools_list.append({
                    "name": info["name"],
                    "description": info["description"],
                    "category": info["category"],
                    "input_schema": info["input_schema"],
                    "dangerous": info.get("dangerous", False),
                })

    if filter_type in ["all", "skills"]:
        for skill_name in registry.get_skill_names():
            if skill_tool_name(skill_name) not in requestable:
                continue
            metadata = registry.get_skill_metadata(skill_name)
            if metadata:
                if category and metadata.category != category:
                    continue
                skills_list.append({
                    "name": metadata.name,
                    "description": metadata.description,
                    "category": metadata.category or "skill",
                    "argument_hint": metadata.argument_hint,
                    "user_invocable": metadata.user_invocable,
                    "tags": metadata.tags,
                })

    return CapabilityListing(tuple(deepcopy(tools_list)), tuple(deepcopy(skills_list)))
