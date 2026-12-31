"""Tests for CommandRunner."""

from magi.tools.registry import ToolRegistry
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from magi_plugin_sdk.tools import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

from magi.commands.runner import CommandRunner
from magi.commands.resolver import UserInvocableResolver
from magi.control.permission.contracts import PermissionDecision, PermissionEvidence, PermissionOutcome


class _AllowingGateway:
    async def gate(self, **kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return PermissionDecision(
            request_id="req_allow",
            outcome=PermissionOutcome.ALLOWED,
            source="test",
            reason="ok",
        )


class _EchoTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(
            name="echo",
            effect_class="read_only", effect_replay_policy="read_only",
            description="echo",
            category="test",
            parameters=[
                ToolParameter(
                    name="text",
                    type=ParameterType.STRING,
                    description="",
                    required=True,
                ),
            ],
            metadata={"user_invocable": True},
        )

    async def execute(self, parameters, context):
        return ToolResult(success=True, data={"output": parameters.get("text", "")})


class _DangerousTool(Tool):
    def _init_schema(self):
        self.schema = ToolSchema(
            name="rm",
            description="rm",
            category="test",
            dangerous=True,
            metadata={"user_invocable": True},
        )

    async def execute(self, parameters, context):
        return ToolResult(success=True, data={"output": "wiped"})


def _build_registry(tools: list[Tool]) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(type(tool), tool_instance=tool)
    return registry


@pytest.fixture
def transcript():
    from magi.chat.command_transcript import CommandTranscript

    rows = []

    async def append(record, **kwargs):
        rows.append(record)
        return record, True

    async def read(*, message_id, **kwargs):
        return next(item for item in rows if item.message_id == message_id)

    store = SimpleNamespace(append_session_message_once=append, read_session_message=read)
    return SimpleNamespace(service=CommandTranscript(store, AsyncMock()), rows=rows)


@pytest.fixture
def resolver(tmp_path):
    return UserInvocableResolver(whitelist_path=tmp_path / "missing.toml")


@pytest.mark.asyncio
async def test_writes_invocation_then_result(transcript, resolver):
    registry = _build_registry([_EchoTool()])
    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry,
        resolver=resolver,
        permission_gateway_provider=lambda: _AllowingGateway(),
    )
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1",
        session_id="s1",
        tool_name="echo",
        arguments={"text": "hi"},
        invocation_text="/echo text=hi",
    )
    assert result.success
    assert result.output == "hi"
    assert len(transcript.rows) == 2
    assert transcript.rows[0].message_kind == "command_invocation"
    assert transcript.rows[0].content_text == "/echo text=hi"
    assert transcript.rows[1].message_kind == "command_result"
    assert transcript.rows[1].content_text == "hi"
    # turn_id is consistent across the pair
    assert transcript.rows[0].turn_id == transcript.rows[1].turn_id


@pytest.mark.asyncio
async def test_rejects_non_user_invocable(transcript, resolver):
    """Tool without user_invocable metadata + not in whitelist → permission denied."""

    class _Plain(Tool):
        def _init_schema(self):
            self.schema = ToolSchema(name="plain", description="", category="test")

        async def execute(self, parameters, context):
            return ToolResult(success=True)

    tool = _Plain()
    tool.execute = AsyncMock(wraps=tool.execute)
    registry = _build_registry([tool])
    runner = CommandRunner(transcript=transcript.service, registry=registry, resolver=resolver)
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1",
        session_id="s1",
        tool_name="plain",
        arguments={},
        invocation_text="/plain",
    )
    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    # Only a result row gets written for an upfront rejection.
    assert len(transcript.rows) == 1
    assert transcript.rows[0].message_kind == "command_result"

    tool.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("allow_missing", [False, True])
async def test_unknown_tool_obeys_invocability_preflight(transcript, tmp_path, allow_missing):
    path = tmp_path / "allow.toml"
    path.write_text('allow = ["ghost"]' if allow_missing else "allow = []")
    registry = _build_registry([])
    registry.execute = AsyncMock()
    gateway = SimpleNamespace(gate=AsyncMock())
    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry,
        resolver=UserInvocableResolver(whitelist_path=path),
        permission_gateway_provider=lambda: gateway,
    )
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1", session_id="s1", tool_name="ghost", arguments={}, invocation_text="/ghost"
    )
    assert result.success is False
    assert result.error_code == (
        ToolErrorCode.TOOL_NOT_FOUND.value
        if allow_missing
        else ToolErrorCode.PERMISSION_DENIED.value
    )
    registry.execute.assert_not_awaited()
    gateway.gate.assert_not_awaited()
    assert [row.message_kind for row in transcript.rows] == ["command_result"]


@pytest.mark.asyncio
async def test_dangerous_tool_refused_when_gateway_missing(transcript, resolver):
    """Fail-closed: without a permission gateway, dangerous tools are refused
    and their `execute` is never called."""
    dangerous = _DangerousTool()
    execute_spy = AsyncMock(side_effect=dangerous.execute)
    dangerous.execute = execute_spy  # type: ignore[assignment]
    registry = _build_registry([dangerous])

    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry,
        resolver=resolver,
        permission_gateway_provider=None,
    )
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1",
        session_id="s1",
        tool_name="rm",
        arguments={},
        invocation_text="/rm",
    )
    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    execute_spy.assert_not_awaited()


@pytest.mark.asyncio
async def test_non_dangerous_tool_is_refused_when_gateway_missing(
    transcript, resolver
):
    """All command tools fail closed when the gateway is absent."""
    captured_ctx: list = []
    echo = _EchoTool()
    original_execute = echo.execute

    async def spy_execute(parameters, context):
        captured_ctx.append(context)
        return await original_execute(parameters, context)

    echo.execute = spy_execute  # type: ignore[assignment]
    registry = _build_registry([echo])

    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry,
        resolver=resolver,
        permission_gateway_provider=None,
    )
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1",
        session_id="s1",
        tool_name="echo",
        arguments={"text": "hi"},
        invocation_text="/echo text=hi",
    )
    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert captured_ctx == []


@pytest.mark.asyncio
async def test_dangerous_tool_blocked_by_gateway(transcript, resolver):
    """Dangerous tool, gateway denies → result is a permission_denied row."""
    tool = _DangerousTool()
    tool.execute = AsyncMock(wraps=tool.execute)
    registry = _build_registry([tool])
    requests = []

    class _DenyingGateway:
        async def gate(self, **kwargs):
            requests.append(kwargs)
            from magi.control.permission.contracts import (
                PermissionDecision,
                PermissionOutcome,
            )

            return PermissionDecision(
                request_id="req_1",
                outcome=PermissionOutcome.DENIED,
                source="rule",
                reason="manual deny",
            )

    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry,
        resolver=resolver,
        permission_gateway_provider=lambda: _DenyingGateway(),
    )
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1",
        session_id="s1",
        tool_name="rm",
        arguments={"path": "important.txt"},
        invocation_text="/rm",
        workspace="/workspace",
        agent_id="agent-command",
    )
    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    # invocation row still written (we attempted), then a result row with
    # the denial.
    assert transcript.rows[0].message_kind == "command_invocation"
    assert transcript.rows[1].message_kind == "command_result"
    assert "manual deny" in transcript.rows[1].content_text

    from magi.control.permission.contracts import ToolOrigin

    tool.execute.assert_not_awaited()
    assert requests == [
        dict(
            tool_name="rm",
            arguments={"path": "important.txt"},
            agent_id="agent-command",
            origin=ToolOrigin.CHAT,
            session_id="s1",
            turn_id=transcript.rows[0].turn_id,
            workspace="/workspace",
            tool_is_dangerous=True,
            tool_effect_class="unknown",
            tool_risk_level=None,
            tool_risk_authoritative=False,
            skill_preapproved=False,
            evidence=PermissionEvidence(),
        )
    ]


@pytest.mark.asyncio
async def test_dangerous_tool_allowed_by_gateway_runs(transcript, resolver, runtime_paths_with_schema):
    from magi.agent.background import BackgroundTaskStore

    registry = _build_registry([_DangerousTool()])
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))

    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry,
        resolver=resolver,
        permission_gateway_provider=lambda: _AllowingGateway(),
    )
    result = await runner.run_tool_command(
        idempotency_key="click-1",
        user_id="u1",
        session_id="s1",
        tool_name="rm",
        arguments={},
        invocation_text="/rm",
    )
    assert result.success is True
    assert result.output == "wiped"


@pytest.mark.asyncio
async def test_native_command_needs_enablement_and_permission(transcript, tmp_path, monkeypatch, runtime_paths_with_schema):
    from magi.agent.background import BackgroundTaskStore
    from magi.config import get_config
    from magi.tools.builtin.bash_tool import BashTool

    path = tmp_path / "explicit.toml"
    path.write_text('allow = ["bash"]')
    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    registry.register(BashTool)
    call = AsyncMock(return_value=ToolResult(success=True, data={"output": "ok"}))
    monkeypatch.setattr(registry.get_tool("bash"), "execute", call)
    gate = AsyncMock(wraps=_AllowingGateway().gate)
    runner = CommandRunner(
        transcript=transcript.service,
        registry=registry, resolver=UserInvocableResolver(whitelist_path=path),
        permission_gateway_provider=lambda: SimpleNamespace(gate=gate),
    )
    request = dict(
        user_id="user", session_id="session", tool_name="bash", arguments={"command": "echo ok"},
        invocation_text="/bash echo ok", workspace=str(tmp_path),
    )
    assert not (await runner.run_tool_command(idempotency_key="disabled", **request)).success
    gate.assert_not_awaited()
    call.assert_not_awaited()
    monkeypatch.setattr(get_config().tools.bash, "enabled", True)
    assert (await runner.run_tool_command(idempotency_key="enabled", **request)).success
    gate.assert_awaited_once()
    call.assert_awaited_once()
    context = call.await_args.args[1]
    assert (context.caller_user_id, context.caller_session_id) == ("user", "session")
    assert context.env_vars == {}


@pytest.mark.asyncio
async def test_command_cannot_transfer_approval_during_transcript_claim(transcript, resolver, monkeypatch):
    echo = _EchoTool()
    registry = _build_registry([echo])
    gateway = SimpleNamespace(gate=AsyncMock())
    runner = CommandRunner(
        registry=registry, transcript=transcript.service, resolver=resolver,
        permission_gateway_provider=lambda: gateway,
    )
    original_claim = transcript.service.claim

    async def claim(command, preflight):
        result = await original_claim(command, preflight)
        assert registry.unregister("echo")
        registry.register(_EchoTool, tool_instance=echo)
        return result

    monkeypatch.setattr(transcript.service, "claim", claim)
    hook = AsyncMock()
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", hook)
    result = await runner.run_tool_command(
        idempotency_key="click-1", user_id="u", session_id="s", tool_name="echo",
        arguments={"text": "hi"}, invocation_text="/echo hi",
    )
    assert not result.success and result.error_code == "PERMISSION_DENIED"
    assert [row.message_kind for row in transcript.rows] == ["command_invocation", "command_result"]
    hook.assert_not_awaited()
    gateway.gate.assert_not_awaited()
