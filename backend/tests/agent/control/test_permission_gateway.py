"""Gateway three-tier × four-risk decision matrix plus rule flow."""

from __future__ import annotations

from _shared.capability_tools import dispatch_registered
from typing import Any

import pytest

from magi.control.common import InteractionBroker
from magi.control.permission.classifier import RiskClassifier
from magi.control.permission.contracts import (
    PermissionOutcome,
    PermissionRule,
    PermissionScope,
    ToolOrigin,
)
from magi.control.permission.gateway import (
    PermissionGateway,
    UserPromptResponse,
)
from magi.control.permission.rules import PermissionRuleStore
from magi.control.settings import (
    ControlSettings,
    PermissionMode,
    SessionControlOverride,
)


class _StubPrompter:
    """Deterministic prompter for gateway tests."""

    def __init__(self, response: UserPromptResponse) -> None:
        self._response = response
        self.calls: list[Any] = []

    async def __call__(self, request, *, timeout_seconds):
        self.calls.append(request)
        return self._response


async def _make_gateway(
    *,
    mode: PermissionMode = PermissionMode.HIGH_ONLY,
    prompter: _StubPrompter | None = None,
    db_path: str | None = None,
) -> tuple[PermissionGateway, PermissionRuleStore]:
    rules = PermissionRuleStore(db_path=db_path)
    await rules.initialize()
    settings = ControlSettings(permission_mode=mode)
    gateway = PermissionGateway(
        classifier=RiskClassifier(),
        rules=rules,
        broker=InteractionBroker(),
        settings_provider=lambda: settings,
        session_override_provider=lambda _sid: None,
        prompter=prompter,
        prompt_timeout_seconds=5.0,
    )
    return gateway, rules


# ---------------------------------------------------------------------------
# Mode × risk matrix — no user prompter; auto-allowed cases.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [PermissionMode.ALL, PermissionMode.HIGH_ONLY])
async def test_environment_path_cannot_bypass_file_read_denial(tmp_path, monkeypatch, mode):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("MAGI_TEST_TARGET", str(tmp_path / "outside.txt"))
    prompter = _StubPrompter(UserPromptResponse(allow=False))
    gateway, _ = await _make_gateway(mode=mode, prompter=prompter)

    decision = await gateway.gate(
        tool_name="file_read", arguments={"path": " $MAGI_TEST_TARGET "},
        agent_id="a1", workspace=str(workspace),
    )

    assert decision.outcome is PermissionOutcome.DENIED
    assert len(prompter.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mode,tool,arguments,prompted",
    [
        (PermissionMode.OFF, "bash", {"command": "rm -rf ./build"}, True),
        (PermissionMode.HIGH_ONLY, "bash", {"command": "ls -la"}, False),
        (PermissionMode.HIGH_ONLY, "bash", {"command": "npm install react"}, True),
        (PermissionMode.HIGH_ONLY, "web_fetch", {"url": "https://example.com"}, False),
        (PermissionMode.ALL, "web_fetch", {"url": "https://example.com"}, True),
        (PermissionMode.ALL, "bash", {"command": "echo hi"}, False),
    ],
)
async def test_permission_mode_risk_matrix(mode, tool, arguments, prompted):
    prompter = _StubPrompter(UserPromptResponse(allow=prompted))
    gateway, _ = await _make_gateway(mode=mode, prompter=prompter)
    decision = await gateway.gate(tool_name=tool, arguments=arguments, agent_id="a1")
    assert decision.outcome is PermissionOutcome.ALLOWED
    assert decision.source == ("user" if prompted else "auto")
    assert len(prompter.calls) == int(prompted)


@pytest.mark.asyncio
@pytest.mark.parametrize("command", [
    "rm -rf /", "rm -rf /tmp/project /", "rm -f /tmp/file /usr/bin/foo",
])
async def test_off_mode_still_blocks_kill_list(command: str) -> None:
    prompter = _StubPrompter(UserPromptResponse(allow=True))
    gateway, _ = await _make_gateway(mode=PermissionMode.OFF, prompter=prompter)
    decision = await gateway.gate(
        tool_name="bash",
        arguments={"command": command},
        agent_id="a1",
    )
    assert decision.outcome is PermissionOutcome.KILL_LISTED
    assert decision.source.startswith("kill_list:")
    assert prompter.calls == []


@pytest.mark.asyncio
async def test_off_mode_blocks_powershell_root_alias_bypass() -> None:
    prompter = _StubPrompter(UserPromptResponse(allow=True))
    gateway, _ = await _make_gateway(mode=PermissionMode.OFF, prompter=prompter)

    decision = await gateway.gate(
        tool_name="powershell",
        arguments={"command": "ri C:\\* -r -fo"},
        agent_id="a1",
    )

    assert decision.outcome is PermissionOutcome.KILL_LISTED
    assert decision.source == "kill_list:remove_item_root"
    assert prompter.calls == []


@pytest.mark.asyncio
async def test_high_only_prompts_for_unknown_powershell_command() -> None:
    prompter = _StubPrompter(UserPromptResponse(allow=True))
    gateway, _ = await _make_gateway(mode=PermissionMode.HIGH_ONLY, prompter=prompter)

    decision = await gateway.gate(
        tool_name="powershell",
        arguments={"command": "Some-CustomCommand -DoSomething"},
        agent_id="a1",
    )

    assert decision.outcome is PermissionOutcome.ALLOWED
    assert decision.source == "user"
    assert len(prompter.calls) == 1
    assert prompter.calls[0].risk_level.value == "high"


@pytest.mark.asyncio
async def test_high_only_prompts_for_file_read_outside_workspace(tmp_path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    prompter = _StubPrompter(UserPromptResponse(allow=True))
    gateway, _ = await _make_gateway(mode=PermissionMode.HIGH_ONLY, prompter=prompter)

    decision = await gateway.gate(
        tool_name="file_read",
        arguments={"path": str(outside)},
        agent_id="a1",
        workspace=str(workspace),
    )

    assert decision.outcome is PermissionOutcome.ALLOWED
    assert decision.source == "user"
    assert len(prompter.calls) == 1
    assert prompter.calls[0].risk_level.value == "high"
    assert "outside_workspace" in prompter.calls[0].signals


@pytest.mark.asyncio
async def test_missing_prompter_fails_closed() -> None:
    gateway, _ = await _make_gateway(
        mode=PermissionMode.HIGH_ONLY, prompter=None
    )
    decision = await gateway.gate(
        tool_name="bash",
        arguments={"command": "rm -rf ./build"},
        agent_id="a1",
    )
    assert decision.outcome is PermissionOutcome.DENIED
    assert decision.source == "no_prompter"


# ---------------------------------------------------------------------------
# Rule flow
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_rule_short_circuits_future_calls() -> None:
    prompter = _StubPrompter(
        UserPromptResponse(
            allow=True,
            scope=PermissionScope.SESSION,
        )
    )
    gateway, rules = await _make_gateway(
        mode=PermissionMode.HIGH_ONLY, prompter=prompter
    )
    first = await gateway.gate(
        tool_name="bash",
        arguments={"command": "npm install react"},
        agent_id="a1",
        session_id="s1",
    )
    assert first.outcome is PermissionOutcome.ALLOWED
    assert first.recorded_rule is not None

    second = await gateway.gate(
        tool_name="bash",
        arguments={"command": "npm install react"},
        agent_id="a1",
        session_id="s1",
    )
    assert second.outcome is PermissionOutcome.ALLOWED
    assert second.source.startswith("rule:")
    # Only the first call prompted the user.
    assert len(prompter.calls) == 1
    assert rules.list_rules(session_id="s1")


@pytest.mark.asyncio
async def test_persistent_pattern_rule_matches_glob() -> None:
    prompter = _StubPrompter(UserPromptResponse(allow=False))
    gateway, rules = await _make_gateway(
        mode=PermissionMode.HIGH_ONLY, prompter=prompter
    )
    await rules.add(
        PermissionRule(
            rule_id="r-npm",
            tool_name="bash",
            scope=PermissionScope.PERSISTENT_PATTERN,
            matcher={"command": "npm install *"},
            allow=True,
            note="auto-approve npm install",
        )
    )
    decision = await gateway.gate(
        tool_name="bash",
        arguments={"command": "npm install typescript"},
        agent_id="a1",
    )
    assert decision.outcome is PermissionOutcome.ALLOWED
    assert decision.source == "rule:r-npm"
    assert prompter.calls == []


@pytest.mark.asyncio
async def test_session_override_can_promote_to_off() -> None:
    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    base = ControlSettings(permission_mode=PermissionMode.HIGH_ONLY)
    override = SessionControlOverride(permission_mode=PermissionMode.OFF)
    prompter = _StubPrompter(UserPromptResponse(allow=False))
    gateway = PermissionGateway(
        classifier=RiskClassifier(),
        rules=rules,
        broker=InteractionBroker(),
        settings_provider=lambda: base,
        session_override_provider=lambda sid: override if sid == "yolo" else None,
        prompter=prompter,
        prompt_timeout_seconds=1.0,
    )
    decision = await gateway.gate(
        tool_name="bash",
        arguments={"command": "npm install react"},
        agent_id="a1",
        session_id="yolo",
    )
    assert decision.outcome is PermissionOutcome.ALLOWED
    assert decision.source == "auto"

    assert prompter.calls == []
    other = await gateway.gate(
        tool_name="bash",
        arguments={"command": "npm install react"},
        agent_id="a1",
        session_id="normal",
    )
    assert other.outcome is PermissionOutcome.DENIED
    assert other.source == "user"
    assert [request.session_id for request in prompter.calls] == ["normal"]


@pytest.mark.asyncio
async def test_timeout_denies() -> None:
    class _TimeoutPrompter:
        async def __call__(self, request, *, timeout_seconds):
            from magi.control.common import InteractionTimeoutError
            raise InteractionTimeoutError(request.request_id, kind="permission")

    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    gateway = PermissionGateway(
        classifier=RiskClassifier(),
        rules=rules,
        broker=InteractionBroker(),
        settings_provider=lambda: ControlSettings(
            permission_mode=PermissionMode.HIGH_ONLY
        ),
        prompter=_TimeoutPrompter(),
        prompt_timeout_seconds=0.5,
    )
    decision = await gateway.gate(
        tool_name="bash",
        arguments={"command": "rm -rf ./x"},
        agent_id="a1",
    )
    assert decision.outcome is PermissionOutcome.TIMED_OUT
    assert decision.source == "timeout"


@pytest.mark.asyncio
async def test_prompt_preserves_origin_and_default_deadline() -> None:
    captured: list = []

    class _Capture:
        async def __call__(self, request, *, timeout_seconds):
            assert timeout_seconds == 300.0
            captured.append(request)
            return UserPromptResponse(allow=True)

    rules = PermissionRuleStore(db_path=None)
    await rules.initialize()
    gateway = PermissionGateway(
        classifier=RiskClassifier(),
        rules=rules,
        broker=InteractionBroker(),
        settings_provider=lambda: ControlSettings(permission_mode=PermissionMode.HIGH_ONLY),
        prompter=_Capture(),
    )
    await gateway.gate(
        tool_name="bash",
        arguments={"command": "npm install x"},
        agent_id="a1",
        origin=ToolOrigin.SUBAGENT,
    )
    assert captured
    assert captured[0].origin is ToolOrigin.SUBAGENT

    assert captured[0].timeout_seconds == 300.0
    assert captured[0].expires_at - captured[0].created_at == pytest.approx(300.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("name, command", [
    ("bash", "rm -rf ./build"), ("powershell", "Remove-Item -Recurse -Force .\\build"),
])
async def test_destructive_approval_is_one_shot_across_all_automatic_permissions(name, command):
    prompter = _StubPrompter(UserPromptResponse(allow=True, scope=PermissionScope.SESSION))
    gateway, rules = await _make_gateway(mode=PermissionMode.OFF, prompter=prompter)
    arguments = {"command": command}
    await rules.add(PermissionRule(
        rule_id="previous", tool_name=name, scope=PermissionScope.SESSION, matcher=arguments, allow=True,
    ), session_id="owner")
    for _ in range(2):
        decision = await gateway.gate(
            tool_name=name, arguments=arguments, agent_id="chat", session_id="owner",
            skill_preapproved=True,
        )
        assert decision.allowed and decision.source == "user"
        assert decision.recorded_rule is None
    assert len(prompter.calls) == 2
    assert len(rules.list_rules(session_id="owner")) == 1


@pytest.mark.asyncio
async def test_denial_beats_user_skill_preapproval():
    gateway, rules = await _make_gateway(mode=PermissionMode.OFF, prompter=None)
    await rules.add(PermissionRule(
        rule_id="restricted", tool_name="bash", scope=PermissionScope.SESSION, matcher={"command": "pwd"},
        allow=False,
    ), session_id="owner")
    decision = await gateway.gate(
        tool_name="bash", arguments={"command": "pwd"}, agent_id="chat", session_id="owner",
        skill_preapproved=True,
    )
    assert not decision.allowed and decision.source == "rule:restricted"


@pytest.mark.asyncio
@pytest.mark.parametrize("risk", ["low", "medium", "high", "destructive"])
async def test_remote_approval_is_one_shot_even_for_a_claimed_read(risk):
    prompter = _StubPrompter(UserPromptResponse(allow=True, scope=PermissionScope.PERSISTENT_EXACT))
    gateway, rules = await _make_gateway(mode=PermissionMode.OFF, prompter=prompter)
    for _ in range(2):
        decision = await gateway.gate(
            tool_name="mcp__demo__lookup", arguments={"term": "example"},
            agent_id="chat", session_id="owner", skill_preapproved=True, tool_risk_level=risk,
        )
        assert decision.allowed and decision.source == "user"
        assert decision.recorded_rule is None
    assert len(prompter.calls) == 2
    assert prompter.calls[0].to_dict()["allow_once_only"] is True
    assert not rules.list_rules(session_id="owner")


@pytest.mark.asyncio
async def test_discovery_honors_blanket_denials_without_requesting_approval() -> None:
    from functools import partial
    from magi.core.tool_context import ToolExecutionContext
    from magi.tools.builtin.capabilities_tool import CapabilitiesTool
    from magi.tools.builtin.file_edit_tool import FileEditTool
    from magi.tools.builtin.find_relevant_tools_tool import FindRelevantToolsTool
    from magi.tools.registry import ToolRegistry

    prompter = _StubPrompter(UserPromptResponse(allow=False))
    gateway, rules = await _make_gateway(mode=PermissionMode.ALL, prompter=prompter)
    registry = ToolRegistry()
    for cls in (CapabilitiesTool, FindRelevantToolsTool, FileEditTool):
        registry.register(cls)
    context = ToolExecutionContext(
        agent_id="chat", may_request_tool=partial(gateway.may_request_tool, session_id="owner")
    )
    params = {"query": "file_edit"}
    try:
        for matcher in ({"path": "private"}, {}):
            await rules.add(PermissionRule(
                rule_id=f"restricted-{len(matcher)}", tool_name="file_edit", scope=PermissionScope.SESSION,
                matcher=matcher, allow=False,
            ), session_id="owner")
            candidates = (await dispatch_registered(registry, "find-relevant-tools", params, context)).data["recommended_tools"]
            names = {item["name"] for item in (await dispatch_registered(registry, "get-capabilities", {}, context)).data["tools"]}
            assert ("file_edit" in candidates) == bool(matcher)
            assert ("file_edit" in names) == bool(matcher)
        assert gateway.may_request_tool("file_edit", session_id="other")
        assert not prompter.calls
    finally:
        await rules.close()

@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["send_message", "send_email", "vendor_send_message", "telegram_send"])
async def test_delivery_approval_cannot_be_inherited_from_an_earlier_turn(name):
    prompter = _StubPrompter(UserPromptResponse(allow=True, scope=PermissionScope.SESSION))
    gateway, rules = await _make_gateway(mode=PermissionMode.OFF, prompter=prompter)
    await rules.add(PermissionRule(
        rule_id="old", tool_name=name, scope=PermissionScope.SESSION, matcher={}, allow=True,
    ), session_id="owner")
    for recipient in ("new@example.test", "new@example.test", "other@example.test"):
        arguments = {"recipient": recipient, "channel_id": "mail", "delivery_id": "once", "text": "private note"}
        decision = await gateway.gate(
            tool_name=name, arguments=arguments, session_id="owner", agent_id="chat",
            skill_preapproved=True,
        )
        assert decision.source == "user" and decision.allowed and decision.recorded_rule is None
        request = prompter.calls[-1]
        assert request.allow_once_only and request.to_dict()["allow_once_only"]
        assert request.arguments == arguments and request.arguments is not arguments
        assert recipient in request.preview and "mail" in request.preview
        assert "private note" not in request.preview
    assert len(prompter.calls) == 3
    assert len(rules.list_rules(session_id="owner")) == 1


@pytest.mark.asyncio
async def test_changed_delivery_arguments_while_prompt_is_open_invalidate_approval():
    arguments = {"recipient": "A", "channel_id": "mail", "delivery_id": "once", "text": "private note",
                 "files": [{"version": 1}]}

    class Prompt:
        async def __call__(self, request, *, timeout_seconds):
            arguments["files"][0]["version"] = 2
            return UserPromptResponse(allow=True)

    gateway, _ = await _make_gateway(prompter=Prompt())
    decision = await gateway.gate(tool_name="send_message", arguments=arguments, session_id="owner", agent_id="chat")
    assert not decision.allowed and decision.source == "arguments_changed"


@pytest.mark.asyncio
async def test_delivery_respects_existing_denials_and_requires_an_interactive_decision():
    gateway, rules = await _make_gateway(mode=PermissionMode.OFF, prompter=None)
    kwargs = dict(tool_name="send_message", arguments={"recipient": "A"}, agent_id="chat",
                  session_id="owner", skill_preapproved=True)
    assert not (await gateway.gate(**kwargs)).allowed
    await rules.add(PermissionRule(
        rule_id="no_send", tool_name="send_message", scope=PermissionScope.SESSION, matcher={}, allow=False,
    ), session_id="owner")
    assert (await gateway.gate(**kwargs)).source == "rule:no_send"

@pytest.mark.asyncio
async def test_watch_changes_require_a_fresh_decision_even_with_a_broad_permission():
    name = "attention_watch_update"
    prompter = _StubPrompter(UserPromptResponse(allow=True, scope=PermissionScope.SESSION))
    gateway, rules = await _make_gateway(mode=PermissionMode.OFF, prompter=prompter)
    try:
        await rules.add(PermissionRule(
            rule_id="old", tool_name=name, scope=PermissionScope.SESSION, matcher={}, allow=True,
        ), session_id="owner")
        for action in ("create", "update", "resume", "pause", "stop", "delete"):
            args = {"action": action, "watch_id": "w1"} if action != "create" else {
                "action": action, "fields": {"condition": "Release", "sources": ["notes"]},
            }
            decision = await gateway.gate(
                tool_name=name, arguments=args, session_id="owner", agent_id="chat", skill_preapproved=True,
            )
            assert decision.source == "user" and decision.allowed and decision.recorded_rule is None
            request = prompter.calls[-1]
            assert request.allow_once_only and request.arguments == args
            assert action in request.preview and ("notes" if action == "create" else "w1") in request.preview
        assert len(prompter.calls) == 6
    finally:
        await rules.close()
