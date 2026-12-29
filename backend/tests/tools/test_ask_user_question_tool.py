"""Validate one-shot host question dispatch and the user-visible result."""

from typing import Any

import pytest

from _shared.capability_tools import invoke_tool
from magi.control.cancel import EventCancelToken
from magi.tools.builtin.ask_user_question_tool import AskUserQuestionTool
from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_capabilities import ControlAskRequest, ToolCapabilities
from magi_plugin_sdk.capability_tools import AskOutcome


class _FakeInteraction:
    """Records the ask call and returns a preset outcome (or raises)."""

    def __init__(self, outcome: AskOutcome | None = None, *, raises: Exception | None = None) -> None:
        self._outcome = outcome
        self._raises = raises
        self.calls: list[ControlAskRequest] = []

    async def __call__(self, request: ControlAskRequest) -> AskOutcome:
        self.calls.append(request)
        if self._raises is not None:
            raise self._raises
        assert self._outcome is not None
        return self._outcome


def _ctx(interaction: Any, **overrides: Any) -> ToolExecutionContext:
    env = {"session_id": "session-1", "turn_id": "turn-1"}
    env.update(overrides.pop("env_vars", {}))
    kwargs: dict[str, Any] = dict(
        agent_id="chat",
        env_vars=env,
        permissions=[],
        enabled_features=[],
        capabilities=ToolCapabilities(interaction=interaction),
    )
    kwargs.update(overrides)
    return ToolExecutionContext(**kwargs)


@pytest.mark.asyncio
async def test_early_cancellation_short_circuits_before_port() -> None:
    """A run cancelled before the tool starts must not reach the port."""
    interaction = _FakeInteraction(
        AskOutcome(answered=True, answer="x", resolution="user", timed_out=False)
    )
    token = EventCancelToken()
    token.cancel("test_cancel")
    result = await invoke_tool(AskUserQuestionTool(),
        {"question": "Proceed?", "timeout_seconds": 30},
        _ctx(interaction, cancellation=token),
    )
    assert result.success is False
    assert result.error_code == "CANCELLED"
    assert interaction.calls == []


@pytest.mark.asyncio
async def test_missing_interaction_capability_fails() -> None:
    result = await invoke_tool(AskUserQuestionTool(),
        {"question": "Proceed?"},
        ToolExecutionContext(
            agent_id="chat",
            env_vars={"session_id": "session-1"},
            permissions=[],
            enabled_features=[],
            capabilities=ToolCapabilities(),
        ),
    )
    assert result.success is False
    assert "interaction capability" in (result.error or "")


@pytest.mark.asyncio
async def test_runtime_error_from_port_maps_to_failure() -> None:
    interaction = _FakeInteraction(raises=RuntimeError("control_session_store binding is not initialized"))
    result = await invoke_tool(AskUserQuestionTool(),
        {"question": "Proceed?"},
        _ctx(interaction),
    )
    assert result.success is False
    assert "not initialized" in (result.error or "")


@pytest.mark.asyncio
async def test_background_without_optin_refused_before_port() -> None:
    interaction = _FakeInteraction(
        AskOutcome(answered=True, answer="x", resolution="user", timed_out=False)
    )
    result = await invoke_tool(AskUserQuestionTool(),
        {"question": "Proceed?"},
        _ctx(interaction, agent_id="background:bg_1", env_vars={"intent": "background_scheduler"}),
    )
    assert result.success is False
    assert "background" in (result.error or "").lower()
    assert interaction.calls == []


@pytest.mark.asyncio
async def test_question_advertises_its_real_limit_and_clips_wait_to_the_parent():
    from magi_plugin_sdk.deadline import Deadline

    tool = AskUserQuestionTool()
    assert tool.get_schema().timeout == 3600
    interaction = _FakeInteraction(
        AskOutcome(answered=False, answer=None, resolution="timeout", timed_out=True)
    )
    result = await Deadline.after(2.0, source="test").run(
        lambda: invoke_tool(tool, {"question": "Ready?", "timeout_seconds": 1200}, _ctx(interaction)),
    )
    assert result.error_code == "TIMEOUT"
    assert 0 < interaction.calls[0].timeout_seconds <= 2.0


@pytest.mark.asyncio
@pytest.mark.parametrize("trigger", ["model", "schedule"])
async def test_ask_binds_original_caller_and_requires_an_interactive_trigger(trigger):
    from magi_plugin_sdk.runtime import InvocationIdentity

    interaction = _FakeInteraction(AskOutcome(True, "yes", "user", False))
    identity = InvocationIdentity(
        principal_id="owner", session_id="verified", trigger=trigger,
        invocation_id="ask", plugin_id="core-tools", connection_id="core",
    )
    ctx = _ctx(interaction, env_vars={"session_id": "other", "user_id": "other"}, invocation=identity)
    result = await invoke_tool(AskUserQuestionTool(), {"question": "Continue?"}, ctx)
    if trigger == "schedule":
        assert not result.success and not interaction.calls
    else:
        assert result.success
        request, = interaction.calls
        assert (request.user_id, request.session_id) == ("owner", "verified")


@pytest.mark.asyncio
@pytest.mark.parametrize("extra", [
    {"options": ["   "]}, {"options": [3]}, {"allow_free_text": False},
    {"timeout_seconds": True}, {"timeout_seconds": float("nan")},
])
async def test_invalid_questions_do_not_open_a_broker_waiter(extra):
    interaction = _FakeInteraction()
    result = await invoke_tool(AskUserQuestionTool(), {"question": "Continue?", **extra}, _ctx(interaction))
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
    assert not interaction.calls
