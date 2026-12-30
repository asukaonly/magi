from __future__ import annotations

from magi.skills.schema import SkillMetadata
from magi.mcp.tool_adapter import build_adapter_class
from magi_plugin_sdk.tools import ParameterType, Tool, ToolParameter, ToolResult, ToolSchema
from magi.core.tool_context import ToolExecutionContext
from magi.tools.builtin.weather_tool import WeatherTool
from magi.tools.discovery_index import ToolDiscoveryCandidate, ToolDiscoveryIndex
from magi.tools.registry import ToolRegistry


class ExternalCalendarTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="external-calendar-freebusy",
            description="Find external calendar free busy availability and meetings.",
            category="external",
            tags=["calendar", "availability"],
        )

    async def execute(
        self,
        parameters: dict,
        context: ToolExecutionContext,
    ) -> ToolResult:
        _ = parameters, context
        return ToolResult(success=True, data={})


class ReadAttachmentProbeTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="read_chat_attachment",
            description=(
                "Read a managed chat attachment from the current session by attachment_id. "
                "Use this for earlier uploaded files, PDFs, text files, and images."
            ),
            category="chat",
            tags=["chat", "attachment", "read"],
            parameters=[
                ToolParameter(
                    name="attachment_id",
                    type=ParameterType.STRING,
                    description="Attachment id from the session attachment references.",
                    required=True,
                ),
            ],
            metadata={
                "task_intents": ["inspect_attachment", "answer_from_uploaded_file"],
                "domains": ["chat", "attachments"],
                "operations": ["read", "inspect"],
            },
        )

    async def execute(
        self,
        parameters: dict,
        context: ToolExecutionContext,
    ) -> ToolResult:
        _ = parameters, context
        return ToolResult(success=True, data={})


class MemoryQueryProbeTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="memory_query",
            description=(
                "Retrieve structured memory context for prior conversations, remembered user "
                "preferences, historical activities, and personal facts."
            ),
            category="memory",
            tags=["memory", "recall", "history"],
            parameters=[
                ToolParameter(
                    name="query",
                    type=ParameterType.STRING,
                    description="The user's memory question, passed through in full.",
                    required=True,
                ),
            ],
            metadata={
                "task_intents": ["recall_memory", "answer_from_history"],
                "domains": ["memory", "history"],
                "operations": ["retrieve", "recall"],
            },
        )

    async def execute(
        self,
        parameters: dict,
        context: ToolExecutionContext,
    ) -> ToolResult:
        _ = parameters, context
        return ToolResult(success=True, data={})


class PhotoResolveProbeTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="photo_library_resolve_photo_refs",
            description=(
                "Resolve photo library image references and prepare selected pictures "
                "for chat attachment delivery."
            ),
            category="external",
            tags=["photo", "image", "picture", "attachment"],
            parameters=[
                ToolParameter(
                    name="asset_ref",
                    type=ParameterType.STRING,
                    description="Reusable photo or image reference from recent chat context.",
                    required=True,
                ),
            ],
        )

    async def execute(
        self,
        parameters: dict,
        context: ToolExecutionContext,
    ) -> ToolResult:
        _ = parameters, context
        return ToolResult(success=True, data={})


def test_discovery_index_searches_tools_and_skills_together(tmp_path) -> None:
    registry = ToolRegistry()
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

    index = ToolDiscoveryIndex.from_registry(registry)
    results = index.search(
        query="帮我找能看日程空档和会议安排的能力，也可能需要天气",
        limit=4,
    )

    names = [item["name"] for item in results]
    assert "skill_calendar-availability" in names
    assert "weather" in names
    assert {item["type"] for item in results} == {"tool", "skill"}


def test_discovery_index_excludes_current_and_internal_tools(tmp_path) -> None:
    registry = ToolRegistry()
    registry.register(WeatherTool)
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

    index = ToolDiscoveryIndex.from_registry(registry)
    results = index.search(
        query="weather forecast",
        limit=4,
        excluded_names={"weather", "skill_weather-planning"},
    )

    assert results == []


def test_discovery_index_covers_external_plugin_mcp_and_skill_sources(tmp_path) -> None:
    registry = ToolRegistry()
    registry.register(ExternalCalendarTool)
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

    index = ToolDiscoveryIndex.from_registry(registry)
    results = index.search(
        query="calendar meeting availability",
        limit=8,
    )

    by_name = {item["name"]: item for item in results}
    assert by_name["external-calendar-freebusy"]["source"] == "external"
    assert by_name["mcp__calendar__list_events"]["source"] == "mcp"
    assert by_name["skill_calendar-availability"]["source"] == "skill"


def test_parameter_description_alone_changes_candidate_retrievability():
    class ProbeTool(Tool):
        parameter_description = "weather forecast"

        def _init_schema(self):
            self.schema = ToolSchema(
                name="probe",
                description="Inspect a record",
                category="utility",
                parameters=[
                    ToolParameter(
                        name="value",
                        type=ParameterType.STRING,
                        description=self.parameter_description,
                    )
                ],
            )

        async def execute(self, parameters, context):
            raise AssertionError("Discovery must not execute candidates")

    registry = ToolRegistry()
    registry.register(ProbeTool)
    unrelated = ToolDiscoveryIndex.from_registry(registry).search(query="attachment", limit=2)
    assert unrelated == []

    class AttachmentProbe(ProbeTool):
        parameter_description = "attachment payload"

    changed = ToolRegistry()
    changed.register(AttachmentProbe)
    results = ToolDiscoveryIndex.from_registry(changed).search(query="attachment", limit=2)
    assert [row["name"] for row in results] == ["probe"]


def test_discovery_index_prefers_memory_for_prior_conversation_questions() -> None:
    registry = ToolRegistry()
    registry.register(MemoryQueryProbeTool)
    registry.register(WeatherTool)
    registry.register(ReadAttachmentProbeTool)

    index = ToolDiscoveryIndex.from_registry(registry)
    results = index.search(
        query="what did I previously say about humid weather",
        limit=2,
    )

    assert results[0]["name"] == "memory_query"
    assert "weather" in {item["name"] for item in results}


def test_discovery_index_keeps_photo_resolution_ahead_of_generic_chat_attachment() -> None:
    registry = ToolRegistry()
    registry.register(ReadAttachmentProbeTool)
    registry.register(PhotoResolveProbeTool)

    index = ToolDiscoveryIndex.from_registry(registry)
    results = index.search(
        query="find the photo from yesterday and attach it to chat",
        limit=2,
    )

    assert results[0]["name"] == "photo_library_resolve_photo_refs"


def test_unsegmented_search_uses_local_terms_without_changing_provider_schemas(tmp_path) -> None:
    from magi.agent.execution.function_calling.tools import build_tools_parameter
    from magi.bootstrap.runtime_tools import register_runtime_tools
    from magi.tools.builtin.catalog import CORE_TOOL_CLASSES

    registry = ToolRegistry()
    for cls in CORE_TOOL_CLASSES:
        registry.register(cls)
    register_runtime_tools(registry)
    registry.register_skill_index({
        "reconcile": SkillMetadata(
            name="reconcile", description="检查报销凭证与发票", directory=tmp_path,
        ),
    })
    index = ToolDiscoveryIndex.from_registry(registry)
    for query, expected in (
        ("列出当前目录", "file_list"), ("看看这个文件夹", "file_list"),
        ("杭州气温", "weather"), ("明天的降水概率", "weather"),
        ("定时执行任务", "schedule"), ("每周重复提醒", "schedule"),
        ("生成一张插图", "image-generation"), ("绘制水彩插画", "image-generation"),
        ("审核这笔报销凭证", "skill_reconcile"),
    ):
        hits = index.search(query=query, limit=1)
        assert hits and hits[0]["name"] == expected, (query, hits)
    matches = index.search(query="file_read", limit=5)
    assert [row["name"] for row in matches] == ["file_read"]
    definitions = build_tools_parameter(registry, ["file_list", "weather", "schedule", "image-generation"])
    assert "search_terms" not in str(definitions)
    assert "目录浏览" not in str(definitions)


def test_local_search_terms_do_not_change_unrelated_scores_or_visibility():
    from dataclasses import replace

    first = ToolDiscoveryCandidate("archive", "tool", "plugin", "Inspect saved records")
    second = replace(first, name="library")
    expanded = replace(first, metadata={"search_terms": ["文件正文", "目录属性", "天气", "图像附件"]})
    baseline = ToolDiscoveryIndex([first, second])
    localized = ToolDiscoveryIndex([expanded, second])
    for query in ("inspect saved records", "file read write", "weather forecast"):
        assert localized.search(query=query, limit=2) == baseline.search(query=query, limit=2)
    assert [r["name"] for r in localized.search(query="查看文件正文", limit=2)] == ["archive"]
    assert not localized.search(query="查看文件正文", limit=2, excluded_names={"archive"})


def test_chinese_file_capabilities_are_discoverable_without_tool_schema_hints():
    from magi.agent.execution.function_calling.tools import build_tools_parameter
    from magi.tools.builtin.catalog import CORE_TOOL_CLASSES

    registry = ToolRegistry()
    for cls in CORE_TOOL_CLASSES:
        registry.register(cls)
    index = ToolDiscoveryIndex.from_registry(registry)
    cases = {
        "file_info": "文件大小和属性",
        "file_read": "打开文本看正文",
        "file_write": "创建文档并写入内容",
        "file_edit": "局部修改并替换文本",
        "grep": "代码里查找内容",
        "glob": "按文件名后缀查找",
        "web-search": "检索网络新闻资讯",
        "read_chat_attachment": "聊天附件",
        "current_time": "现在几点",
    }
    for name, query in cases.items():
        hits = index.search(query=query, limit=2)
        assert name in {item["name"] for item in hits}, (query, hits)
    definitions = build_tools_parameter(registry, list(cases))
    assert all(
        term not in str(definitions)
        for name in cases
        for term in registry.get_tool_info(name)["metadata"]["search_terms"]
    )


def test_generic_file_and_search_nouns_do_not_add_action_or_web_intent():
    index = ToolDiscoveryIndex([
        ToolDiscoveryCandidate("save", "tool", "plugin", "write"),
        ToolDiscoveryCandidate("load", "tool", "plugin", "read"),
        ToolDiscoveryCandidate("request", "tool", "plugin", "web"),
    ])
    assert not index.search(query="文件搜索", limit=3)

def test_name_scores_are_independent_of_tool_description_length() -> None:
    from dataclasses import replace

    lookup = ToolDiscoveryCandidate("tax_lookup", "tool", "plugin", "Compute a rate.")
    skill = ToolDiscoveryCandidate("tax_policy", "skill", "skill", "Collect regulations.")

    def scores(candidate: ToolDiscoveryCandidate) -> list[tuple[str, float]]:
        hits = ToolDiscoveryIndex([candidate, skill]).search(query="lookup tax", limit=2)
        return [(hit["name"], hit["score"]) for hit in hits]

    initial = scores(lookup)
    assert [name for name, _ in initial] == ["tax_lookup", "skill_tax_policy"]
    assert scores(replace(lookup, description="More detail about the operation. " * 30)) == initial


def test_only_literal_identifier_words_contribute_to_name_scores() -> None:
    index = ToolDiscoveryIndex([
        ToolDiscoveryCandidate("cat", "tool", "plugin", "Show a document"),
        ToolDiscoveryCandidate("weather", "tool", "plugin", "Other capabilities"),
        ToolDiscoveryCandidate("forecast_lookup", "tool", "plugin", "Predict the weather"),
    ])
    assert not index.search(query="educate", limit=2)
    assert [r["name"] for r in index.search(query="天气", limit=3)] == ["forecast_lookup"]
    assert [r["name"] for r in index.search(query="weather", limit=3)] == ["weather"]


def test_short_exact_names_still_require_live_visibility() -> None:
    index = ToolDiscoveryIndex([
        ToolDiscoveryCandidate("x", "tool", "plugin", "Compute a rate."),
        ToolDiscoveryCandidate("xx", "skill", "skill", "Collect regulations."),
    ])
    assert [r["name"] for r in index.search(query="x", limit=2)] == ["x"]
    assert not index.search(query="x", limit=2, include_names={"skill_xx"})
    assert not index.search(query="x", limit=2, excluded_names={"x"})
    assert not index.search(query="x", limit=0)
