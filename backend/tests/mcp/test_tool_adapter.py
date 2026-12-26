import pytest
from magi_plugin_sdk.tools import ParameterType

from magi.core.tool_context import ToolExecutionContext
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

    async def call_remote(self, server_id, tool_name, args, timeout_ms):
        FakeManager.last_call = (server_id, tool_name, args, timeout_ms)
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
    names = {p.name for p in schema.parameters}
    assert names == {"title", "body", "labels"}
    title = next(p for p in schema.parameters if p.name == "title")
    assert title.required is True and title.type == ParameterType.STRING
    labels = next(p for p in schema.parameters if p.name == "labels")
    assert labels.type == ParameterType.ARRAY
    assert labels.array_item_type == ParameterType.STRING

    result = await approved(inst, {"title": "Bug"})
    assert result.success is True
    assert FakeManager.last_call == ("github", "create_issue", {"title": "Bug"}, 30000)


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
