"""Only explicit commands under the Magi configuration directory can receive hook data."""

from __future__ import annotations

import json

import pytest

from magi.hooks.user_settings import load_user_hook_handlers
from magi.hooks.registry import HookRegistry


@pytest.fixture
def settings_path(tmp_path):
    path = tmp_path / "service" / "hooks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [None, "{not json", "[]", '{"PreToolUse":null}'])
async def test_unavailable_settings_leave_registry_unchanged(settings_path, content):
    from magi_plugin_sdk.hooks import HookContext, HookDecision, HookEventType
    from magi.hooks.gateway import HookGateway

    registry = HookRegistry()

    async def existing(ctx):
        return HookDecision.deny("existing policy")

    registry.register(HookEventType.PRE_TOOL_USE, existing)
    if content is not None:
        settings_path.write_text(content)
    assert await load_user_hook_handlers(registry, path=settings_path) == 0
    assert registry.total() == 1
    decision = await HookGateway(registry).dispatch(
        HookContext(event_type=HookEventType.PRE_TOOL_USE)
    )
    assert decision.reason == "existing policy"


@pytest.mark.asyncio
async def test_loaded_hooks_preserve_event_matcher_and_command(settings_path, tmp_path, hook_command):
    from magi_plugin_sdk.hooks import HookContext, HookEventType, HookOutcome
    from magi.hooks.gateway import HookGateway

    calls = tmp_path / "calls.txt"

    def spec(label, **kwargs):
        return {
            "command": hook_command(f"with open({str(calls)!r}, 'a') as stream: print({label!r}, file=stream)"),
            **kwargs,
        }

    settings_path.write_text(json.dumps({
        "PreToolUse": [
            spec("pre-a", matcher="Bash"),
            spec("pre-b", matcher="Bash", timeout_s=5),
            spec("invalid", matcher=123),
            spec("unsupported", type="python"),
            spec("invalid-deadline", timeout_s=False),
            spec("invalid-negative", timeout_s=-1),
            spec("non-finite", timeout_s=float("inf")),
        ],
        "PostSkillUse": [spec("post-skill")],
        "Stop": [spec("unsupported")],
        "TotallyMadeUp": [spec("unknown-event")],
    }))
    registry = HookRegistry()
    assert await load_user_hook_handlers(registry, path=settings_path) == 3
    assert registry.total() == 3
    gateway = HookGateway(registry)
    for event, matcher, expected in [
        (HookEventType.PRE_TOOL_USE, "Other", []),
        (HookEventType.PRE_TOOL_USE, "Bash", ["pre-a", "pre-b"]),
        (HookEventType.POST_SKILL_USE, None, ["pre-a", "pre-b", "post-skill"]),
        (HookEventType.POST_TOOL_USE, "Bash", ["pre-a", "pre-b", "post-skill"]),
    ]:
        decision = await gateway.dispatch(HookContext(event_type=event, matcher_key=matcher))
        assert decision.outcome == HookOutcome.CONTINUE
        assert (calls.read_text().splitlines() if calls.exists() else []) == expected


@pytest.mark.asyncio
async def test_foreign_settings_are_never_loaded(settings_path, tmp_path, monkeypatch):
    foreign = tmp_path / ".claude" / "settings.json"
    foreign.parent.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_CLAUDE_SETTINGS_PATH", str(foreign))
    foreign.write_text(json.dumps({
        "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "exit 2"}]}]},
        "UserPromptSubmit": [{"command": "exit 2"}],
    }))
    assert not settings_path.exists()
    registry = HookRegistry()
    assert await load_user_hook_handlers(registry, path=settings_path) == registry.total() == 0


@pytest.mark.asyncio
async def test_supported_events_only(settings_path, caplog):
    from magi_plugin_sdk.hooks import HookEventType

    names = [event.value for event in HookEventType] + [
        "SessionStart", "Stop", "SubagentStop", "PreCompact", "Notification"
    ]
    settings_path.write_text(json.dumps({name: [{"command": "never-log-this"}] for name in names}))
    registry = HookRegistry()
    assert await load_user_hook_handlers(registry, path=settings_path) == registry.total() == 5
    assert "never-log-this" not in caplog.text
    assert caplog.text.count("Unsupported shell hook event") == 5
