from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from _shared.chat_handler import chat_context
from magi.agent.task_agents.common import UserMessagePayload
from magi.agent.task_agents.handlers.contracts import ChatReplyContext
import magi.config as config_module
from agent.agent_run_helpers import StubToolNames

from magi.agent.execution.capability_resolver import CapabilityResolver
from magi.agent.execution.function_calling.tools import build_tools_parameter
from magi.chat.task_agent.coordinator import (
    ChatExecutionCoordinator,
    _attachment_resolver_tools,
)
from magi.agent.task_agents.handlers import TurnAdmissionDecision
from magi.config.models import AppConfig
from magi.tools.builtin.web_fetch_tool import WebFetchTool
from magi.tools.builtin.web_search_tool import WebSearchTool
from magi.tools.registry import ToolRegistry


class _Registry(StubToolNames):
    def __init__(self) -> None:
        self.tools = {
            "find-relevant-tools",
            "memory_query",
            "file_write",
            "photo_resolver",
            "verify",
            "weather",
            "web-search",
            "web-fetch",
        }

    def list_tools(self, *, category=None, enabled_features=None):  # type: ignore[no-untyped-def]
        _ = enabled_features
        if category == "control":
            return []
        return sorted(self.tools)

    def get_tool_info(self, name: str):  # type: ignore[no-untyped-def]
        return {
            "name": name,
            "description": f"{name} capability",
            "category": "test",
            "input_schema": {"type": "object", "properties": {}, "required": []},
        }

    def get_skill_names(self):  # type: ignore[no-untyped-def]
        return ["calendar-review"]

    def get_skill_metadata(self, name: str):  # type: ignore[no-untyped-def]
        if name != "calendar-review":
            return None
        return SimpleNamespace(
            description="Review meetings and calendar availability",
            category="calendar",
            tags=["meeting"],
            argument_hint="date range",
            context="calendar review",
        )

    def get_tool(self, name: str):  # type: ignore[no-untyped-def]
        schema = SimpleNamespace(
            name=name,
            effect_class="local_write" if name == "file_write" else "read_only",
            effect_replay_policy="unknown" if name == "file_write" else "read_only",
            dangerous=False,
            requires_auth=False,
            metadata={},
        )
        return SimpleNamespace(get_schema=lambda: schema)


def test_default_web_tools_are_exposed_without_discovery_or_task_classification() -> None:
    resolution = CapabilityResolver(_Registry()).resolve()

    assert resolution.initial_exposed_tools == (
        "find-relevant-tools",
        "memory_query",
        "web-search",
        "web-fetch",
    )
    assert resolution.default_tools == ("web-search", "web-fetch")
    assert set(resolution.default_tools).isdisjoint(resolution.resident_tools)
    assert resolution.to_event_payload()["default_tools"] == ["web-search", "web-fetch"]
    assert resolution.required_tools == ()
    assert "skill_calendar-review" not in resolution.candidate_tools
    assert "weather" not in resolution.candidate_tools


@pytest.mark.parametrize("tool_name", ["web-search", "web-fetch"])
@pytest.mark.parametrize(
    "availability", ["enabled", "disabled", "unregistered", "feature_disabled", "host_only"]
)
def test_default_web_tools_respect_registry_availability(
    monkeypatch: pytest.MonkeyPatch, tool_name: str, availability: str
) -> None:
    config = AppConfig()
    monkeypatch.setattr(config_module, "get_config", lambda: config)
    registry = ToolRegistry()
    for tool_class in (WebSearchTool, WebFetchTool):
        tool = tool_class()
        if tool.schema.name == tool_name:
            if availability == "unregistered":
                continue
            if availability == "disabled":
                getattr(config.tools, tool_name.replace("-", "_")).enabled = False
            elif availability == "feature_disabled":
                tool.schema.feature_flags = ["web_access"]
            elif availability == "host_only":
                tool.schema.metadata["invocation_triggers"] = ["host"]
        registry.register(tool_class, tool_instance=tool)

    resolution = CapabilityResolver(registry).resolve(enabled_features=[])
    expected = {"web-search", "web-fetch"}
    if availability != "enabled":
        expected.remove(tool_name)
    assert set(resolution.default_tools) == expected
    assert set(resolution.initial_exposed_tools) == expected
    assert resolution.resident_tools == ()
    assert {
        item["function"]["name"]
        for item in build_tools_parameter(registry, list(resolution.initial_exposed_tools))
    } == expected


def test_explicit_and_continuity_web_pins_do_not_duplicate_defaults() -> None:
    resolution = CapabilityResolver(_Registry()).resolve(
        pinned_tools=["web-search"],
        required_tools=["web-fetch"],
        recent_tool_errors=[{"tool_name": "web-search"}],
    )

    assert resolution.initial_exposed_tools.count("web-search") == 1
    assert resolution.initial_exposed_tools.count("web-fetch") == 1
    assert resolution.required_tools == ("web-fetch",)
    assert resolution.pinned_tools == ("web-search", "web-fetch")
    assert resolution.continuity_pinned_tools == ("web-search",)


def test_attachment_resolver_is_pinned_with_resident_tools() -> None:
    resolution = CapabilityResolver(_Registry()).resolve(
        required_tools=["photo_resolver"],
    )

    assert "photo_resolver" in resolution.pinned_tools
    assert "photo_resolver" in resolution.initial_exposed_tools
    assert set(resolution.resident_tools).issubset(resolution.initial_exposed_tools)


def test_pinned_local_write_also_exposes_validation_tool() -> None:
    resolution = CapabilityResolver(_Registry()).resolve(
        pinned_tools=["file_write"],
    )

    assert resolution.pinned_tools == ("file_write", "verify")
    assert resolution.initial_exposed_tools == (
        "find-relevant-tools",
        "memory_query",
        "web-search",
        "web-fetch",
        "file_write",
        "verify",
    )


def test_explicit_reply_asset_tools_are_pinned_but_implicit_context_is_not() -> None:
    payload = {
        "asset_refs": [
            {"asset_ref_id": "photo-1", "resolver_tool": "photo_resolver"},
            {"asset_ref_id": "photo-2", "resolver_tool": "photo_resolver"},
        ]
    }
    reply = ChatReplyContext("m", "user", "photo", True, True, structured_payload=payload)
    explicit = chat_context(UserMessagePayload("owner", "s", "describe"), reply_context=reply)
    implicit = replace(explicit, reply_context=replace(reply, is_explicit_reply=False))

    assert _attachment_resolver_tools(explicit) == ["photo_resolver"]
    assert _attachment_resolver_tools(implicit) == []


@pytest.mark.parametrize("requirement", ["pinned_tools", "required_tools"])
def test_model_without_tool_calls_rejects_exposure_but_preserves_only_hard_requirements(
    requirement,
):
    resolution = CapabilityResolver(_Registry()).resolve(
        **{requirement: ["weather"]}, model_supports_tool_calls=False
    )
    assert resolution.initial_exposed_tools == ()
    assert resolution.default_tools == ()
    assert resolution.required_tools == (("weather",) if requirement == "required_tools" else ())
    assert {"weather", "web-search", "web-fetch"}.issubset(
        item.tool_name for item in resolution.rejected_tools
    )
    assert {item.reason_code for item in resolution.rejected_tools} == {
        "model_tool_calls_unsupported"
    }


@pytest.mark.asyncio
async def test_ordinary_user_text_does_not_change_initial_tool_schema() -> None:
    registry = _Registry()
    coordinator = ChatExecutionCoordinator(
        tool_registry=registry,
        handler_registry=SimpleNamespace(),
        agent_run_handler=SimpleNamespace(),
    )

    def context(message: str):
        return chat_context(UserMessagePayload("owner", "s", message))

    first = await coordinator.resolve_capabilities(
        context("只回复收到，不要使用工具。"),
        TurnAdmissionDecision(run_kind="chat", execution_mode=None),
    )
    second = await coordinator.resolve_capabilities(
        context("解释 HTTPS，不需要搜索。"),
        TurnAdmissionDecision(run_kind="chat", execution_mode=None),
    )

    assert first.tools == second.tools
    assert {"web-search", "web-fetch"}.issubset(first.tools)
    assert build_tools_parameter(registry, first.tools) == build_tools_parameter(
        registry,
        second.tools,
    )


@pytest.mark.asyncio
async def test_inline_skill_pins_tool_names_once_and_retains_argument_rules():
    registry = _Registry()
    registry.tools.update({"read_file", "bash"})
    coordinator = ChatExecutionCoordinator(
        tool_registry=registry, handler_registry=SimpleNamespace(), agent_run_handler=SimpleNamespace(),
    )
    rules = ["read_file", "bash(git diff *)", "bash(git status)"]
    context = chat_context(UserMessagePayload("owner", "s", "review", skill_invocation={
        "name": "review", "content_hash": "id", "rendered_prompt": "Review changes.", "allowed_tools": rules,
    }))
    admission = await coordinator.admit_context(context)
    await coordinator.resolve_capabilities(context, admission)
    assert admission.capability_resolution.pinned_tools == ("read_file", "bash")
    assert [rule.display for rule in admission.skill_preapproval_rules] == rules
