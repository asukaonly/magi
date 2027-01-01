"""Memory query tool for retrieving memories across the rewritten L0-L4 layers."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.source_query import SourceScope
from magi_plugin_sdk.tools import (
    ToolParameter,
    ToolResult,
    ToolSchema,
    ParameterType,
)

_QUERY_MODE_DESCRIPTION = (
    "The retrieval mode that best matches the user's intent. Pick exactly one. "
    "Examples:\n"
    '  - exact_fact: "What\'s my default editor?" / "我喜欢什么音乐" / "我爸的电话".\n'
    '  - current_state: "What am I working on right now?" / "我现在的项目是什么".\n'
    '  - episode_recall: "What did I do at 3pm yesterday?" / "上周二的会议讨论了什么".\n'
    '  - experience_recall: "Tell me about that Japan trip" / "回忆一下那次日本旅行".\n'
    '  - cross_session: "How many times did I talk about X?" / "列出所有讨论过 X 的会话".\n'
    '  - temporal_compare: "How has my code style changed?" / "和上个月相比我看的网站有什么变化".\n'
    '  - summary: "Recap what I did last week" / "总结一下我上周" (broad period recap, multiple kinds of activity).\n'
    '  - activity_summary: "What did I browse yesterday?" / "我最近在 Chrome 上看什么" / "我这周听了什么音乐" '
    "(one specific kind of activity within a time window — pair with summary_categories).\n"
    '  - strategy: "How did I solve this kind of bug last time?" / "之前那套部署流程是怎么走的".'
)


def _build_summary_categories_description(categories: tuple[str, ...]) -> str:
    if categories:
        catalog = ", ".join(categories)
        return (
            "Optional summary category filter for activity_summary or summary modes. "
            f"Available categories in this deployment: {catalog}. "
            "Pick the one that matches the user's activity. "
            "Omit this field if none of the available categories clearly fit; "
            "the retrieval pipeline will still rank candidates across all sources."
        )
    return (
        "Optional summary category filter for activity_summary or summary modes. "
        "No category profiles are currently registered in this deployment. "
        "Omit this field; the retrieval pipeline will rank candidates across "
        "all available sources."
    )


def _query_parameter() -> ToolParameter:
    return ToolParameter(
        name="query",
        type=ParameterType.STRING,
        description=(
            "The user's memory question, passed through in full and verbatim. "
            "Keep the ENTIRE question — do NOT distill it to a topic, drop clauses, "
            "or split a multi-part / relational question into pieces. "
            "Relational and multi-hop questions (e.g. 'albums of the singer I like', "
            "'my coworker's boss') must be passed whole; the memory engine resolves the "
            "hops itself. Match the user's language."
        ),
        required=True,
    )


def _time_range_parameter() -> ToolParameter:
    return ToolParameter(
        name="time_range",
        type=ParameterType.OBJECT,
        description=(
            'Optional time constraint. Use {"as_of": ISO8601|unix_seconds|common_date_text} '
            "for the state at one exact historical point; "
            'use {"relative": "<n>d|<n>h|<n>w"} '
            '(e.g. {"relative": "7d"} for last week) or '
            '{"start": ISO8601|unix_seconds|common_date_text, "end": ISO8601|unix_seconds|common_date_text}. '
            "Common date text examples: YYYY/MM/DD, YYYY-MM-DD, YYYY-MM-DD HH:MM:SS. "
            "Date-only end boundaries expand to the end of that day. "
            "Omit when the user's intent is "
            "lifetime/profile lookup."
        ),
        required=False,
    )


def _query_mode_parameter() -> ToolParameter:
    return ToolParameter(
        name="query_mode",
        type=ParameterType.STRING,
        description=(
            "Pick the retrieval mode by the SHAPE of the answer the user wants. "
            "Use 'cross_session' when they want to ENUMERATE multiple facts/items "
            "(e.g. 'which cafes have I been to', 'list the repos I cloned'). "
            "'current_state' for a single current value/preference; "
            "'episode_recall' for a narrative of what happened in a session; "
            "'experience_recall' for a coherent remembered period/project/trip; "
            "'temporal_compare' for before/after; 'summary'/'activity_summary' for "
            "digests; 'strategy' for how-to/procedures; 'exact_fact' for a single "
            "specific fact. If unsure, omit it and the system falls back to "
            "heuristic detection."
        ),
        required=False,
        enum=[
            "exact_fact",
            "current_state",
            "episode_recall",
            "experience_recall",
            "cross_session",
            "temporal_compare",
            "summary",
            "activity_summary",
            "strategy",
        ],
    )


def _summary_categories_parameter(categories: tuple[str, ...]) -> ToolParameter:
    return ToolParameter(
        name="summary_categories",
        type=ParameterType.ARRAY,
        array_item_type=ParameterType.STRING,
        description=_build_summary_categories_description(categories),
        required=False,
    )


def _limit_parameter() -> ToolParameter:
    return ToolParameter(
        name="limit",
        type=ParameterType.INTEGER,
        description="Maximum number of results to return.",
        required=False,
        default=20,
        min_value=1,
        max_value=100,
    )


def _memory_query_parameters(
    categories: tuple[str, ...],
) -> list[ToolParameter]:
    # Account selectors are resolved and authorized by the host coordinator.
    return [
        _query_parameter(),
        ToolParameter(name="source_scope", type=ParameterType.OBJECT, required=False,
            description="Optional explicit source restriction: domain (mail/calendar/notes), provider (gmail/qq), account (connection name or email), object_id or thread_id. Omit when the user did not name a source. Never invent identifiers."),
        ToolParameter(name="retrieval_policy", type=ParameterType.STRING, required=False,
            default="auto", enum=["auto", "memory_only", "verify_source"],
            description="auto recalls memory and checks relevant connected sources when needed; memory_only never queries sources; verify_source explicitly verifies the source now."),
        _time_range_parameter(),
        _query_mode_parameter(),
        _summary_categories_parameter(categories),
        _limit_parameter(),
        ToolParameter(name="page_offset", type=ParameterType.INTEGER, required=False, default=0,
            min_value=0, max_value=99,
            description="Continue with pagination.next_offset, keeping the same query and source restrictions. Pages recheck current memory; they are not an exhaustive snapshot."),
        ToolParameter(name="archive_cursor", type=ParameterType.STRING, required=False,
            description="Search the next window of older local archives with pagination.next_archive_cursor and the same query and filters. Reset page_offset for a new window. Never invent a cursor or combine it with read_event_id or verify_source."),
        ToolParameter(name="read_event_id", type=ParameterType.STRING, required=False,
            description="Read a retained event and its neighboring conversation using a returned memory_ref. Never invent a reference. Source objects still use source_scope.object_id."),
        ToolParameter(name="read_reply", type=ParameterType.BOOLEAN, required=False,
            description="With read_event_id only, request this assistant's verified reply to that user message."),
        ToolParameter(name="read_offset", type=ParameterType.INTEGER, required=False, default=0, min_value=0,
            description="Continue a long original record using its read.next_offset, with the same read_event_id."),
    ]


def _memory_query_metadata() -> dict[str, Any]:
    return {
        "task_intents": ["recall_context"],
        "domains": ["memory"],
        "operations": ["recall", "verify"],
        "query_shapes": ["prior_session", "user_preference", "historical_fact"],
        "tool_hint": "Use for personal information, conversations, preferences, mail and connected sources. Set source_scope only when the user names a source; auto verifies relevant sources when retained evidence is insufficient or current state is needed.",
    }


class MemoryQueryTool(CapabilityTool):
    """Tool for querying memories across L0-L4."""

    def _init_schema(self) -> None:
        self.schema = self._build_schema("memory_query", ())

    def catalog_schema(self, categories: tuple[str, ...]) -> ToolSchema:
        """Expose the currently registered categories without caching deployment state."""
        schema = self.get_schema()
        return self._build_schema(schema.name, categories) if categories else schema

    @staticmethod
    def _build_schema(name: str, categories: tuple[str, ...]) -> ToolSchema:
        schema = ToolSchema(
            name=name,
            description=(
                "Search personal information through one entry: retained memory and relevant connected sources, including mail. "
                "Use this tool for questions about prior conversations, activities, relationships, "
                "user preferences, personal facts, mail, current source state, summaries, or learned execution experience. "
                "The host checks freshness and coverage. Preserve source restrictions and do not infer absence from incomplete evidence."
            ),
            category="memory",
            parameters=_memory_query_parameters(categories),
            tags=["memory", "search", "history"],
            effect_class="read_only",
            effect_replay_policy="read_only",
            timeout=60,
            metadata=_memory_query_metadata(),
        )

        document = schema.json_input_schema()
        properties = document["properties"]
        if isinstance(properties, dict):
            properties["source_scope"] = SourceScope.model_json_schema()
        schema.input_schema = document
        return schema

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        """Only declared selectors can influence retrieval."""
        if parameters.keys() - {item.name for item in self.get_schema().parameters}:
            return False, "Unrecognized memory selector. The host supplies owner, scope and dialogue."
        valid, error = await super().validate_parameters(parameters)
        if not valid:
            return False, error
        if parameters.get("read_reply") and not parameters.get("read_event_id"):
            return False, "A reply read needs a specific original."
        if any(not isinstance(item, str) for item in parameters.get("summary_categories", ())):
            return False, "Summary categories must be strings."
        try:
            SourceScope.model_validate(parameters.get("source_scope", {}))
        except ValidationError:
            return False, "Invalid source restriction."
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        """Return governed results without exposing personal records or service handles."""
        lookup = context.services.lookup
        if lookup is None:
            return ToolResult(
                success=False, error="The memory_query service is unavailable.", error_code="CAPABILITY_UNAVAILABLE",
            )
        try:
            return ToolResult(success=True, data=await lookup())
        except PermissionError:
            return ToolResult(success=False, error="Memory lookup is unavailable.", error_code="POLICY_BLOCKED")
        except TimeoutError:
            return ToolResult(success=False, error="Memory search timed out", error_code="TIMEOUT")
        except Exception:
            # Backend exception text can include source paths or private content.
            return ToolResult(success=False, error="Memory search failed", error_code="EXECUTION_ERROR")
