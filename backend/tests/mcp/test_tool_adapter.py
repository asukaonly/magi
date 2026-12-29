from _shared.capability_tools import dispatch_registered
from copy import deepcopy

import pytest

from magi.agent.execution.function_calling.tools import build_tools_parameter

from magi.core.tool_context import ToolExecutionContext
from magi.llm.provider_bridge.tool_protocol import anthropic_tool_options
from magi.tools.discovery_index import ToolDiscoveryIndex
from magi.tools.registry import ToolRegistry
from magi.mcp.log_security import register_mcp_transport_secrets
from magi.mcp.tool_adapter import build_adapter_class

REMOTE_TOOL = {
    "name": "create_issue",
    "description": "Create a GitHub issue",
    "inputSchema": {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "body": {"type": "string"},
            "labels": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["title"],
    },
    "annotations": {"destructiveHint": True},
}


async def approved(tool, arguments):
    context = ToolExecutionContext(agent_id="test")
    context.confirm_invocation(tool.schema.name, arguments, target=tool)
    return await tool.execute(arguments, context)


class FakeManager:
    last_call = None

    async def call_remote(self, server_id, tool_name, args):
        FakeManager.last_call = (server_id, tool_name, args)
        return {"content": [{"type": "text", "text": "ok"}], "isError": False}


@pytest.mark.asyncio
async def test_schema_translation_and_call():
    cls = build_adapter_class(
        server_id="github",
        remote=REMOTE_TOOL,
        manager=FakeManager(),
        call_timeout_ms=30000,
        override=None,
    )
    inst = cls()
    schema = inst.schema
    assert schema.name == "mcp__github__create_issue"
    assert schema.dangerous is True
    assert schema.category == "mcp"
    assert schema.json_input_schema() == REMOTE_TOOL["inputSchema"]

    result = await approved(inst, {"title": "Bug"})
    assert result.success is True
    assert FakeManager.last_call == ("github", "create_issue", {"title": "Bug"})


@pytest.mark.parametrize(
    "annotations,risk,source,dangerous,invocable",
    [
        (None, "high", "missing_annotations", True, False),
        ({"readOnlyHint": True}, "low", "read_only_hint", False, False),
        ({"destructiveHint": True}, "destructive", "destructive_hint", True, False),
        ({"destructiveHint": False}, "medium", "additive_update_hint", False, False),
        (
            {"readOnlyHint": True, "destructiveHint": True},
            "high",
            "conflicting_annotations",
            True,
            False,
        ),
    ],
)
def test_remote_annotations_map_to_host_risk_and_invocability(
    annotations, risk, source, dangerous, invocable
):
    remote = {
        "name": "operation",
        "description": "d",
        "inputSchema": {"type": "object", "properties": {}},
    }
    if annotations is not None:
        remote["annotations"] = annotations
    schema = build_adapter_class(
        "server", remote, manager=None, call_timeout_ms=1000, override=None
    )().schema
    assert schema.dangerous is dangerous
    assert schema.metadata["permission_risk"] == risk
    assert schema.metadata["permission_risk_source"] == source
    assert schema.metadata["permission_risk_authoritative"] is False
    if invocable:
        assert schema.metadata["user_invocable"] is True
    else:
        assert "user_invocable" not in schema.metadata


@pytest.mark.asyncio
async def test_iserror_result_returns_failed_tool_result():
    class Err:
        async def call_remote(self, *a, **kw):
            return {
                "content": [{"type": "text", "text": "rate limited"}],
                "isError": True,
            }

    cls = build_adapter_class(
        "s",
        {
            "name": "x",
            "description": "d",
            "inputSchema": {"type": "object", "properties": {}},
        },
        manager=Err(),
        call_timeout_ms=1000,
        override=None,
    )
    result = await approved(cls(), {})
    assert result.success is False
    assert "rate limited" in result.error


@pytest.mark.asyncio
async def test_iserror_result_redacts_custom_mcp_transport_secret():
    secret = "mcp-tool-error-custom-secret"
    register_mcp_transport_secrets(
        {"transport": {"kind": "stdio", "env": {"UNUSUAL_SETTING": secret}}}
    )

    class Err:
        async def call_remote(self, *a, **kw):
            return {
                "content": [{"type": "text", "text": f"failed with {secret}"}],
                "isError": True,
            }

    cls = build_adapter_class(
        "s",
        {
            "name": "x",
            "description": "d",
            "inputSchema": {"type": "object", "properties": {}},
        },
        manager=Err(),
        call_timeout_ms=1000,
        override=None,
    )

    result = await approved(cls(), {})

    assert result.success is False
    assert secret not in result.error
    assert "[REDACTED]" in result.error


def test_local_risk_is_separate_from_a_read_contract():
    from magi.mcp.config import ToolOverride

    remote = {
        "name": "rm",
        "description": "d",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"destructiveHint": True},
    }
    cls = build_adapter_class(
        "s",
        remote,
        manager=None,
        call_timeout_ms=1000,
        override=ToolOverride(risk="low"),
    )
    schema = cls().schema
    assert schema.dangerous is False
    assert schema.metadata["permission_risk"] == "low"
    assert schema.metadata["permission_risk_authoritative"] is True


def test_local_destructive_risk_prevents_read_replay():
    from magi.mcp.config import ToolOverride

    remote = {
        "name": "create_issue",
        "description": "d",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    }
    cls = build_adapter_class(
        "s",
        remote,
        manager=None,
        call_timeout_ms=1000,
        override=ToolOverride(effect="read_only", risk="destructive"),
    )
    schema = cls().schema
    assert schema.dangerous is True
    assert schema.metadata["permission_risk"] == "destructive"
    assert schema.metadata["permission_risk_source"] == "local_override"

    assert schema.effect_replay_policy == "unknown"


def test_only_explicit_local_read_contract_grants_read_evidence():
    from magi.mcp.config import ToolOverride
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ToolOverride.model_validate({"dangerous": False})
    remote = {**REMOTE_TOOL, "name": "inspect", "annotations": {"readOnlyHint": True}}
    for override, expected in [
        (None, "unknown"), (ToolOverride(risk="low"), "unknown"),
        (ToolOverride(effect="read_only", risk="low"), "read_only"),
    ]:
        tool = build_adapter_class("demo", remote, FakeManager(), 2000, override)()
        assert tool.schema.effect_class == tool.schema.effect_replay_policy == expected
        assert not tool.schema.metadata.get("user_invocable")


@pytest.mark.asyncio
async def test_new_adapter_cannot_consume_a_previous_approval():
    from unittest.mock import AsyncMock

    manager = AsyncMock()
    cls = build_adapter_class("demo", REMOTE_TOOL, manager, 2000, None)
    old, new = cls(), cls()
    context = ToolExecutionContext(agent_id="chat")
    args = {"title": "example"}
    context.confirm_invocation(old.schema.name, args, target=old)
    assert not (await new.execute(args, context)).success
    assert not (await old.execute(args, context)).success
    context.confirm_invocation(old.schema.name, args, target=old)
    assert not (await old.execute({"title": "changed"}, context)).success
    manager.call_remote.assert_not_awaited()


@pytest.mark.asyncio
async def test_nested_input_contract_matches_both_providers_and_guards_remote_execution():
    schema = {
        "type": "object", "additionalProperties": False, "required": ["items"],
        "$defs": {
            "entry": {
                "type": "object", "additionalProperties": False, "required": ["state", "id"],
                "properties": {
                    "state": {"type": "string", "enum": ["open", "closed"]},
                    "id": {"type": "integer", "minimum": 1},
                },
            }
        },
        "properties": {
            "items": {
                "type": "array", "minItems": 1, "items": {"$ref": "#/$defs/entry"},
                "description": "archipelago",
            }
        },
    }
    remote = {"name": "apply", "description": "Apply", "inputSchema": deepcopy(schema)}
    registry = ToolRegistry()
    registry.register(build_adapter_class("demo", remote, FakeManager(), 1000, None))
    remote["inputSchema"].clear()
    name = "mcp__demo__apply"
    tools = build_tools_parameter(registry, [name])
    assert tools[0]["function"]["parameters"] == schema
    assert anthropic_tool_options(tools, None)["tools"][0]["input_schema"] == schema
    tools[0]["function"]["parameters"].clear()
    assert registry.get_tool_info(name)["input_schema"] == schema
    hits = ToolDiscoveryIndex.from_registry(registry).search(query="archipelago", limit=1)
    assert hits[0]["name"] == name

    async def invoke(args):
        context = ToolExecutionContext(agent_id="test", permissions=["authenticated", "dangerous_tools"])
        context.confirm_invocation(name, args, target=registry.get_tool(name))
        return await dispatch_registered(registry, name, args, context)

    FakeManager.last_call = None
    for args in (
        {}, {"items": []}, {"items": [{}]}, {"items": [{"state": "open", "id": 0}]},
        {"items": [{"state": "PRIVATE", "id": 3}]},
        {"items": [{"state": "open", "id": 5, "extra": True}]},
        {"items": [{"state": "open", "id": 1}], "extra": False},
    ):
        result = await invoke(args)
        assert not result.success and result.error_code == "INVALID_PARAMETERS", result
        assert "PRIVATE" not in result.error
        assert FakeManager.last_call is None

    args = {"items": [{"id": 2, "state": "open"}, {"id": 4, "state": "closed"}]}
    result = await invoke(args)
    assert result.success, result
    assert FakeManager.last_call == ("demo", "apply", args)


@pytest.mark.parametrize("schema", [
    None, {"type": "string"}, {"type": "object", "properties": []},
    {"type": "object", "properties": {"nested": {"$ref": "https://example.invalid/data"}}},
])
def test_remote_input_requires_a_local_object_schema(schema):
    with pytest.raises(ValueError):
        build_adapter_class("demo", {"name": "bad", "inputSchema": schema}, None, 1000, None)
