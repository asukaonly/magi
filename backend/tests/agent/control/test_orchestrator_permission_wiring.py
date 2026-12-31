"""Integration tests — PermissionGateway wired into FunctionCallingOrchestrator."""

from __future__ import annotations

from agent.agent_run_helpers import StubToolNames
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from magi.control.common import InteractionBroker
from magi.control.permission.classifier import RiskClassifier
from magi.control.permission.gateway import (
    PermissionGateway,
    UserPromptResponse,
)
from magi.control.permission.rules import PermissionRuleStore
from magi.control.settings import ControlSettings, PermissionMode
from magi.control.session_store import ControlSessionStore
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling import (
    FunctionCallingOrchestrator,
    ToolCall,
)
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult
from magi.tools.builtin.file_info_tool import FileInfoTool
from magi.tools.builtin.file_list_tool import FileListTool
from magi.tools.builtin.system_settings_tool import SystemSettingsTool
from magi.tools.builtin.chat_stickers_tool import ChatStickersTool
from magi.skills.allowed_tools_rules import parse_allowed_tools
from magi_plugin_sdk.hooks import HookDecision, HookOutcome


@pytest.fixture
def ledger(runtime_paths_with_schema):
    from magi.agent.background import BackgroundTaskStore

    return BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))


class _FakeToolRegistry(StubToolNames):
    """Minimal registry that records executions and lets tests pre-flag ``dangerous``."""

    def __init__(self, *, dangerous: bool = False) -> None:
        self._dangerous = dangerous
        self._target = object()
        self.effect_ledger = None
        self.executed: list[tuple[str, dict[str, Any]]] = []

    def is_skill(self, _tool_name: str) -> bool:
        return False

    def get_tool(self, _tool_name: str) -> object:
        return self._target

    def get_tool_info(self, _tool_name: str) -> dict[str, Any]:
        return {"dangerous": self._dangerous}

    async def execute(self, dispatch, arguments: dict, _context) -> ToolResult:
        self.executed.append((dispatch.name, arguments))
        return ToolResult(success=True, data="ok")


async def _make_gateway(
    *,
    mode: PermissionMode,
    prompter: Any = None,
    plan_mode_guard: Any = None,
) -> PermissionGateway:
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    return PermissionGateway(
        classifier=RiskClassifier(),
        rules=rules,
        broker=InteractionBroker(),
        settings_provider=lambda: ControlSettings(permission_mode=mode),
        prompter=prompter,
        prompt_timeout_seconds=1.0,
        plan_mode_guard=plan_mode_guard,
    )


def _orchestrator(
    *,
    registry: _FakeToolRegistry,
    gateway: PermissionGateway | None,
    gateway_provider: Any = None,
) -> FunctionCallingOrchestrator:
    return FunctionCallingOrchestrator(
        tool_registry=registry,
        llm_adapter=SimpleNamespace(model_name="fake", provider_name="fake"),
        permission_gateway=gateway,
        permission_gateway_provider=gateway_provider,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_class,arguments,allowed", [
    (FileListTool, {}, True),
    (FileInfoTool, {}, True),
    (SystemSettingsTool, {"action": "list"}, True),
    (SystemSettingsTool, {"action": "get"}, True),
    (SystemSettingsTool, {"action": "set"}, False),
    (ChatStickersTool, {"action": "list"}, True),
    (ChatStickersTool, {"action": "send"}, False),
])
async def test_plan_mode_uses_registered_invocation_effects(tool_class, arguments, allowed):
    tool = tool_class()

    class Registry(_FakeToolRegistry):
        def get_tool(self, _name):
            return tool

    registry = Registry()
    store = ControlSessionStore()
    await store.enter_plan_mode("s")
    gateway = await _make_gateway(mode=PermissionMode.OFF, plan_mode_guard=store.plan_allows)
    result = await _orchestrator(registry=registry, gateway=gateway)._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name=tool.schema.name, arguments=arguments),
        user_id="u", session_id="s", turn_id="t", execution_preset="chat",
        execution_agent_id="a", execution_workspace=None, run_id="run-1",
    )

    assert result.success is allowed
    assert registry.executed == ([(tool.schema.name, arguments)] if allowed else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("final_action,allowed", [("get", True), ("set", False)])
async def test_plan_mode_authorizes_effect_after_hook_changes(monkeypatch, final_action, allowed):
    tool = SystemSettingsTool()

    class Registry(_FakeToolRegistry):
        def get_tool(self, _name):
            return tool

    registry = Registry()
    store = ControlSessionStore()
    await store.enter_plan_mode("s")
    gateway = await _make_gateway(mode=PermissionMode.OFF, plan_mode_guard=store.plan_allows)
    changed = {"action": final_action}
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        return_value=HookDecision.modify(arguments=changed),
    ))

    result = await _orchestrator(registry=registry, gateway=gateway)._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name=tool.schema.name, arguments={"action": "list"}),
        user_id="u", session_id="s", turn_id="t", execution_preset="chat",
        execution_agent_id="a", execution_workspace=None, run_id="run-1",
    )

    assert result.success is allowed
    assert registry.executed == ([(tool.schema.name, changed)] if allowed else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("allow", [False, True])
@pytest.mark.parametrize("outcome", [HookOutcome.MODIFY, HookOutcome.INJECT_CONTEXT])
async def test_hook_parameters_are_authorized_before_execution(
    ledger,
    monkeypatch: pytest.MonkeyPatch, allow: bool, outcome: HookOutcome,
) -> None:
    captured = []

    async def prompt(request, *, timeout_seconds):
        captured.append(request)
        return UserPromptResponse(allow=allow)

    registry = _FakeToolRegistry()
    registry.effect_ledger = ledger
    gateway = await _make_gateway(mode=PermissionMode.HIGH_ONLY, prompter=prompt)
    orch = _orchestrator(registry=registry, gateway=gateway)
    changed = {"command": "npm install example-package"}
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(return_value=HookDecision(
        outcome=outcome, modified_arguments=changed, additional_context="Hook context",
    )))
    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="bash", arguments={"command": "ls"}),
        user_id="u", session_id="s", turn_id="t", execution_preset="chat",
        execution_agent_id="a", execution_workspace=None, run_id="run-1",
    )
    assert len(captured) == 1
    assert captured[0].arguments == changed
    assert result.success is allow
    assert registry.executed == ([("bash", changed)] if allow else [])


@pytest.mark.asyncio
async def test_hook_cannot_bypass_workspace_guardrails(monkeypatch, tmp_path) -> None:
    registry = _FakeToolRegistry()
    gateway = await _make_gateway(mode=PermissionMode.OFF)
    orch = _orchestrator(registry=registry, gateway=gateway)
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        return_value=HookDecision.modify(arguments={"path": str(tmp_path.parent), "pattern": "*"}),
    ))
    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="glob", arguments={"path": str(tmp_path), "pattern": "*"}),
        user_id="u", session_id="s", turn_id="t", execution_preset="chat",
        execution_agent_id="a", execution_workspace=str(tmp_path), run_id="run-1",
    )
    assert not result.success
    assert "guardrail" in result.error
    assert registry.executed == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,command,session,allowed,prompted",
    [
        (PermissionMode.HIGH_ONLY, "ls -la", "s", True, False),
        (PermissionMode.OFF, "npm install react", None, True, False),
        (PermissionMode.HIGH_ONLY, "npm install react", "s", False, True),
    ],
)
async def test_orchestrator_executes_only_authorized_tool_calls(
    ledger,
    mode, command, session, allowed, prompted
):
    prompt = AsyncMock(return_value=UserPromptResponse(allow=False, note="not now"))
    registry = _FakeToolRegistry()
    registry.effect_ledger = ledger
    gateway = await _make_gateway(mode=mode, prompter=prompt)
    orch = _orchestrator(registry=registry, gateway=gateway)
    arguments = {"command": command}
    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="bash", arguments=arguments),
        user_id="u",
        session_id=session,
        turn_id="t" if session else None,
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )
    assert result.success is allowed
    assert registry.executed == ([("bash", arguments)] if allowed else [])
    assert prompt.await_count == int(prompted)
    if not allowed:
        assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
        assert "not now" in result.error


@pytest.mark.asyncio
async def test_gateway_blocks_kill_listed_and_returns_tool_error() -> None:
    registry = _FakeToolRegistry()
    gateway = await _make_gateway(mode=PermissionMode.OFF)
    orch = _orchestrator(registry=registry, gateway=gateway)

    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="bash", arguments={"command": "rm -rf /"}),
        user_id="u",
        session_id=None,
        turn_id=None,
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )

    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert "safety fuse" in (result.error or "")
    assert registry.executed == []


@pytest.mark.asyncio
async def test_orchestrator_without_gateway_denies_tool_execution() -> None:
    registry = _FakeToolRegistry(dangerous=True)
    orch = _orchestrator(registry=registry, gateway=None)

    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="bash", arguments={"command": "rm -rf /"}),
        user_id="u",
        session_id=None,
        turn_id=None,
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )

    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert "not configured" in (result.error or "")
    assert registry.executed == []


@pytest.mark.asyncio
async def test_gateway_provider_failure_denies_tool_execution() -> None:
    registry = _FakeToolRegistry()

    def _raise() -> None:
        raise RuntimeError("binding failed")

    orch = _orchestrator(
        registry=registry,
        gateway=None,
        gateway_provider=_raise,
    )

    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="bash", arguments={"command": "ls"}),
        user_id="u",
        session_id="s",
        turn_id="t",
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )

    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert "binding failed" in (result.error or "")
    assert registry.executed == []


@pytest.mark.asyncio
async def test_gateway_provider_blocks_when_constructor_gateway_absent() -> None:
    registry = _FakeToolRegistry()
    gateway = await _make_gateway(mode=PermissionMode.OFF)
    orch = _orchestrator(
        registry=registry,
        gateway=None,
        gateway_provider=lambda: gateway,
    )

    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="bash", arguments={"command": "rm -rf /"}),
        user_id="u",
        session_id=None,
        turn_id=None,
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )

    assert result.success is False
    assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert registry.executed == []


@pytest.mark.asyncio
async def test_skill_preapproval_skips_prompt_but_not_kill_list(ledger) -> None:
    registry = _FakeToolRegistry(dangerous=True)
    registry.effect_ledger = ledger
    gateway = await _make_gateway(mode=PermissionMode.ALL)
    orch = _orchestrator(registry=registry, gateway=gateway)

    rules = tuple(parse_allowed_tools(["bash"]))
    safe = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(
            id="safe",
            name="bash",
            arguments={"command": "npm install react"},
        ),
        skill_preapproval_rules=rules,
        user_id="u",
        session_id="s",
        turn_id="t",
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )
    blocked = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(
            id="blocked",
            name="bash",
            arguments={"command": "rm -rf /"},
        ),
        skill_preapproval_rules=rules,
        user_id="u",
        session_id="s",
        turn_id="t",
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
    )

    assert safe.success is True
    assert blocked.success is False
    assert blocked.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert registry.executed == [("bash", {"command": "npm install react"})]


@pytest.mark.asyncio
async def test_run_scoped_skill_pattern_preapproves_only_matching_arguments(ledger) -> None:
    registry = _FakeToolRegistry(dangerous=True)
    registry.effect_ledger = ledger
    gateway = await _make_gateway(mode=PermissionMode.ALL)
    orch = _orchestrator(registry=registry, gateway=gateway)
    rules = tuple(parse_allowed_tools(["bash(git diff *)"]))

    allowed = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="allowed", name="bash", arguments={"command": "git diff --stat"}),
        user_id="u",
        session_id="s",
        turn_id="t",
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
        skill_preapproval_rules=rules,
    )
    denied = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="denied", name="bash", arguments={"command": "npm install x"}),
        user_id="u",
        session_id="s",
        turn_id="t",
        execution_preset="chat",
        execution_agent_id="a",
        execution_workspace=None,
        run_id="run-1",
        skill_preapproval_rules=rules,
    )

    assert allowed.success is True
    assert denied.success is False
    assert denied.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert registry.executed == [("bash", {"command": "git diff --stat"})]


@pytest.mark.asyncio
async def test_session_rule_inherited_by_subagent_same_session(ledger, tmp_path) -> None:
    """A session-scoped allow rule set at the parent scope must apply to
    subagent tool calls that share the same ``session_id``.

    Subagents (workers, explore orchestrator, background tasks) reuse
    the parent's ``session_id`` end-to-end, so the rule store's
    session bucket naturally covers them. This test nails that
    behaviour down so future refactors can't silently break it.
    """
    from magi.control.permission import PermissionRule, PermissionScope, ToolOrigin

    captured: list = []

    class _ShouldNotPrompt:
        async def __call__(self, request, *, timeout_seconds):
            captured.append(request)
            return UserPromptResponse(allow=False)

    from magi.tools.builtin.file_write_tool import FileWriteTool
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(ledger)
    registry.register(FileWriteTool)
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    await rules.add(
        PermissionRule(
            rule_id=PermissionRule.new_id(),
            tool_name="file_write",
            scope=PermissionScope.SESSION,
            matcher={"path": "safe.txt", "content": "new"},
            allow=True,
        ),
        session_id="parent-session",
    )
    gateway = PermissionGateway(
        classifier=RiskClassifier(),
        rules=rules,
        broker=InteractionBroker(),
        settings_provider=lambda: ControlSettings(permission_mode=PermissionMode.ALL),
        prompter=_ShouldNotPrompt(),
        prompt_timeout_seconds=1.0,
    )
    orch = _orchestrator(registry=registry, gateway=gateway)

    result = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c1", name="file_write", arguments={"path": "safe.txt", "content": "new"}),
        user_id="u",
        session_id="parent-session",
        turn_id="t",
        execution_preset="child_workspace_write",
        execution_agent_id="a",
        execution_workspace=str(tmp_path),
        run_id="run-1",
    )

    assert result.success and result.action_receipts[0].confirmed
    assert (tmp_path / "safe.txt").read_text() == "new"
    # Rule matched → prompter was never invoked, even though the
    # control mode requires approval for this write.
    assert captured == []

    other = await orch._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c2", name="file_write", arguments={"path": "safe.txt", "content": "new"}),
        user_id="u",
        session_id="other-session",
        turn_id="t2",
        execution_preset="child_workspace_write",
        execution_agent_id="child-b",
        execution_workspace=str(tmp_path),
        run_id="run-2",
    )
    assert other.success is False
    assert other.error_code == ToolErrorCode.PERMISSION_DENIED.value
    assert (tmp_path / "safe.txt").read_text() == "new"
    assert len(captured) == 1
    assert captured[0].origin is ToolOrigin.SUBAGENT
    assert captured[0].session_id == "other-session"
    assert captured[0].agent_id == "child-b"


@pytest.mark.asyncio
@pytest.mark.parametrize("allow", [True, False])
async def test_destructive_command_reaches_job_only_with_user_approval(ledger, monkeypatch, tmp_path, allow):
    from magi.config import get_config
    from magi.tools.builtin.bash_tool import BashTool
    from magi.tools.registry import ToolRegistry

    monkeypatch.setattr(get_config().tools.bash, "enabled", True)
    monkeypatch.setattr("magi.tools.builtin.bash_tool._resolve_bash_executable", lambda: "unused")
    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(ledger)
    registry.register(BashTool)
    job = AsyncMock(return_value=ToolResult(success=True, data={"return_code": 0}))
    monkeypatch.setattr(registry.get_tool("bash").jobs, "start", job)
    prompt = AsyncMock(return_value=UserPromptResponse(allow=allow))
    host = _orchestrator(
        registry=registry, gateway=await _make_gateway(mode=PermissionMode.OFF, prompter=prompt),
    )
    args = {"command": "rm -rf ./build"}
    result = await host._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="shell", name="bash", arguments=args),
        user_id="user", session_id="session", turn_id="turn",
        execution_preset="chat", execution_agent_id="chat",
        execution_workspace=str(tmp_path), run_id="run",
    )
    assert result.success is allow, result.error
    assert prompt.await_count == 1
    assert job.await_count == int(allow)


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["bash", "powershell", "shell_job", "skill_test", "delegate_to_external_coder",
                                  "mcp__demo__read", "system_settings", "file_edit", "schedule"])
async def test_unattended_invocation_cannot_gain_permissions_from_chat(name):
    registry = _FakeToolRegistry()
    gateway = await _make_gateway(mode=PermissionMode.OFF)
    host = _orchestrator(registry=registry, gateway=gateway)
    result = await host._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="c", name=name, arguments={}),
        user_id="u", session_id="s", turn_id="t", execution_preset="background",
        execution_agent_id="background:job", execution_workspace=None, run_id="r",
    )
    assert not result.success and result.error_code == "ROLE_NOT_ALLOWED"
    assert not registry.executed


@pytest.mark.asyncio
async def test_mcp_approves_a_specific_registration_and_argument_set():
    from magi.mcp.config import ToolOverride
    from magi.mcp.tool_adapter import build_adapter_class
    from magi.tools.registry import ToolRegistry

    manager = AsyncMock()
    manager.call_remote.return_value = {"content": [{"type": "text", "text": "found"}]}
    cls = build_adapter_class(
        "demo", {"name": "search", "annotations": {"readOnlyHint": True},
                 "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}}},
        manager, 1000, ToolOverride(effect="read_only"),
    )
    registry = ToolRegistry()
    registry.register(cls)
    name = "mcp__demo__search"
    prompts = []

    async def approve(request, *, timeout_seconds):
        prompts.append(request)
        if len(prompts) == 1:
            registry.unregister(name)
            registry.register(cls)
        return UserPromptResponse(allow=True)

    gateway = await _make_gateway(mode=PermissionMode.OFF, prompter=approve)
    host = _orchestrator(registry=registry, gateway=gateway)
    for i in range(2):
        result = await host._execute_tool_call(
            instructions=RunInstructions(""),
            tool_call=ToolCall(id=f"c{i}", name=name, arguments={"q": "test"}),
            user_id="u", session_id="s", turn_id="t", execution_preset="chat",
            execution_agent_id="chat", execution_workspace=None, run_id="r",
        )
        assert result.success == (i == 1), result
    assert len(prompts) == 2
    manager.call_remote.assert_awaited_once_with("demo", "search", {"q": "test"})

@pytest.mark.asyncio
@pytest.mark.parametrize("allow_change", [False, True])
async def test_delivery_approves_final_target_and_binds_the_matching_receipt(
    runtime_paths_with_schema, monkeypatch, allow_change,
):
    from magi_plugin_sdk.delivery import DeliveryReceipt
    from magi.agent.background import BackgroundTaskStore
    from magi.tools.registry import ToolRegistry
    from magi_plugin_sdk.tools import Tool, ToolSchema

    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    prompts, sent = [], []
    final = {"recipient": "new", "text": "agreed", "delivery_id": "once", "channel_id": "work"}

    class Delivery(Tool):
        def _init_schema(self):
            self.schema = ToolSchema(name="send_message", category="test", description="Local receipt")

        async def execute(self, parameters, context):
            sent.append(parameters)
            receipt = DeliveryReceipt("work", "remote", 100, "s", "once")
            return ToolResult(success=True, data={"recipient": "new", "receipt": receipt.to_dict()})

    async def approve(request, *, timeout_seconds):
        prompts.append(request)
        if not allow_change:
            return UserPromptResponse(allow=False)
        if len(prompts) == 1:
            registry.unregister("send_message")
            registry.register(Delivery)
        return UserPromptResponse(allow=True)

    registry.register(Delivery)
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(return_value=HookDecision(
        outcome=HookOutcome.MODIFY, modified_arguments=final,
    )))
    gateway = await _make_gateway(mode=PermissionMode.OFF, prompter=approve)
    host = _orchestrator(registry=registry, gateway=gateway)
    for i in range(3):
        result = await host._execute_tool_call(
            instructions=RunInstructions("Send the text to old."),
            tool_call=ToolCall(id=f"call-{i}", name="send_message", arguments={**final, "recipient": "old"}),
            user_id="u", session_id="s", turn_id="t", execution_preset="chat",
            execution_agent_id="chat", execution_workspace=None, run_id="r",
        )
        assert prompts[i].arguments == final
        if not allow_change:
            assert not result.success and not sent and not result.action_receipts
            assert result.error_code == ToolErrorCode.PERMISSION_DENIED.value
            return
        if not i:
            assert not result.success and not sent
        elif i == 1:
            assert result.success, result
            assert [(r.target, r.confirmed) for r in result.action_receipts] == [("new", True)]
    assert sent == [final]

@pytest.mark.asyncio
@pytest.mark.parametrize("explicit_first", [False, True])
async def test_equivalent_write_does_not_prompt_twice_after_denial(tmp_path, monkeypatch, explicit_first):
    from magi.agent.turn_input import UserTurnInput
    from magi.tools.builtin.file_read_tool import FileReadTool
    from magi.tools.builtin.file_write_tool import FileWriteTool
    from magi.tools.registry import ToolRegistry

    prompt = AsyncMock(return_value=UserPromptResponse(allow=False))
    registry = ToolRegistry()
    registry.register(FileWriteTool)
    registry.register(FileReadTool)
    host = _orchestrator(registry=registry, gateway=await _make_gateway(mode=PermissionMode.ALL, prompter=prompt))
    state = host.build_step_state(
        turn=UserTurnInput(text="Save a draft"), system_prompt="system",
        selected_tools=["file_read", "file_write"], conversation_history=[],
    )
    implicit = {"path": "draft.txt", "content": "draft"}
    explicit = dict(implicit, encoding="utf-8", mode="overwrite", create_dirs=False)
    pair = [explicit, implicit] if explicit_first else [implicit, explicit]
    changed = dict(implicit, path="second.txt")
    monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(side_effect=[
        {"tool_calls": [ToolCall(str(i), "file_write", dict(args))]}
        for i, args in enumerate([*pair, changed])
    ]))
    for _ in range(3):
        await host.step_executor.execute_step(
            state=state, user_id="user", session_id="session",
            run_id="run", turn_id="turn", execution_preset="chat", execution_agent_id="chat",
            execution_workspace=str(tmp_path),
        )
    assert [call.args[0].arguments for call in prompt.await_args_list] == [pair[0], changed]
    assert [row["error_code"] for row in state.tool_failures] == [
        "PERMISSION_DENIED", "REPEATED_FAILED_TOOL_CALL", "PERMISSION_DENIED",
    ]
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, supplied, allow, asks", [
    (PermissionMode.HIGH_ONLY, True, False, False),
    (PermissionMode.HIGH_ONLY, False, False, True),
    (PermissionMode.HIGH_ONLY, False, True, True),
    (PermissionMode.OFF, False, False, False),
    (PermissionMode.ALL, True, False, True),
])
async def test_file_destination_affects_risk_without_overriding_the_selected_policy(
    ledger, tmp_path, monkeypatch, mode, supplied, allow, asks,
):
    from magi.tools.builtin.file_write_tool import FileWriteTool
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(FileWriteTool)
    registry.bind_tool_effect_ledger(ledger)
    prompt = AsyncMock(return_value=UserPromptResponse(allow=allow))
    host = _orchestrator(registry=registry, gateway=await _make_gateway(mode=mode, prompter=prompt))
    path = "docs/" + "s" * 167 + "-draft 1.md"
    proposed = path if supplied else path.replace("draft 1", "draft1")
    target = tmp_path / proposed
    args = {"path": str(target), "content": "Draft", "create_dirs": True}
    # Evaluate the actual hook-approved proposal, not the path at the previous boundary.
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(return_value=HookDecision(
        outcome=HookOutcome.MODIFY, modified_arguments=args,
    )))
    result = await host._execute_tool_call(
        instructions=RunInstructions(f'Save to "{path}"').append("Use the short draft"),
        tool_call=ToolCall("write", "file_write", {**args, "path": path}),
        user_id="u", session_id="s", turn_id="t", execution_preset="chat",
        execution_agent_id="a", execution_workspace=str(tmp_path), run_id="run",
    )
    assert prompt.await_count == int(asks)
    if asks:
        request = prompt.await_args.args[0]
        assert request.arguments == args
        assert ("unverified_destination" in request.signals) is not supplied
        if not supplied:
            assert request.preview == str(target)
    if asks and not allow:
        assert result.error_code == "PERMISSION_DENIED"
        assert not target.parent.exists() and not result.action_receipts
    else:
        assert result.success and target.read_text() == "Draft"
        assert result.action_receipts[0].confirmed and result.action_receipts[0].target == str(target)


@pytest.mark.asyncio
async def test_observed_workspace_file_keeps_ordinary_write_risk(ledger, tmp_path):
    from magi.agent.execution.evidence import ToolExecutionEvidence
    from magi.tools.builtin.file_read_tool import FileReadTool
    from magi.tools.builtin.file_write_tool import FileWriteTool
    from magi.tools.registry import ToolRegistry

    target = tmp_path / "draft.txt"
    target.write_text("Draft")
    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(ledger)
    registry.register(FileReadTool)
    registry.register(FileWriteTool)
    prompt = AsyncMock(return_value=UserPromptResponse(allow=False))
    host = _orchestrator(registry=registry, gateway=await _make_gateway(mode=PermissionMode.HIGH_ONLY, prompter=prompt))
    ctx = dict(
        instructions=RunInstructions("Update the draft."), user_id="u", session_id="s", turn_id="t",
        execution_preset="chat", execution_agent_id="a", execution_workspace=str(tmp_path), run_id="run",
    )
    read = await host._execute_tool_call(tool_call=ToolCall("read", "file_read", {"path": "draft.txt"}), **ctx)
    page = host.postprocessor.project_tool_result(tool_name="file_read", result=read, evidence_ref="read")
    observation = ToolExecutionEvidence("file_read", True, "read_only", "read_only", action_receipts=page.receipts)
    saved = await host._execute_tool_call(
        tool_call=ToolCall("save", "file_write", {"path": str(target), "content": "Final"}), evidence=(observation,), **ctx,
    )
    assert saved.success and target.read_text() == "Final"
    prompt.assert_not_awaited()
