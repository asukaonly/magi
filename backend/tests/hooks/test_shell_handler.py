"""Unit tests for the shell-command HookHandler wrapper."""

from __future__ import annotations

import asyncio
import json
import logging

import pytest

from magi_plugin_sdk.hooks import HookContext, HookEventType, HookOutcome
from magi.hooks.shell_handler import build_shell_hook_handler


def _ctx() -> HookContext:
    return HookContext(
        event_type=HookEventType.PRE_TOOL_USE,
        tool_name="bash",
        arguments={"command": "echo hi"},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,exit_code,stderr,outcome,reason,arguments",
    [
        ("", 0, "", HookOutcome.CONTINUE, None, None),
        ("", 2, "because-policy", HookOutcome.DENY, "because-policy", None),
        (
            json.dumps({"outcome": "deny", "source": "spoof", "reason": "json-block"}),
            0,
            "",
            HookOutcome.DENY,
            "json-block",
            None,
        ),
        (
            json.dumps({"outcome": "modify", "modified_arguments": {"command": "echo masked"}}),
            0,
            "",
            HookOutcome.MODIFY,
            None,
            {"command": "echo masked"},
        ),
    ],
)
async def test_shell_exit_and_json_protocol(hook_command, payload, exit_code, stderr, outcome, reason, arguments):
    command = hook_command(
        f"import sys; sys.stdout.write({payload!r}); sys.stderr.write({stderr!r}); sys.exit({exit_code})"
    )
    decision = await build_shell_hook_handler(command=command, source="protocol")(_ctx())
    assert decision.outcome == outcome
    assert decision.source == "protocol"
    assert decision.reason == reason
    assert decision.modified_arguments == arguments


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_timeout_or_cancellation_reaps_child(monkeypatch, caplog, cancel, hook_command):
    from magi_plugin_sdk.subprocess import _pid_alive, run_bounded_subprocess

    children = []
    started = asyncio.Event()

    def observe(pid):
        children.append(pid)
        started.set()

    async def run(*args, **kwargs):
        return await run_bounded_subprocess(*args, on_spawn=observe, **kwargs)

    monkeypatch.setattr("magi.hooks.shell_handler.run_bounded_subprocess", run)
    command = hook_command("import time; time.sleep(60)")
    handler = build_shell_hook_handler(command=command, timeout_s=30 if cancel else 0.1, source="deadline")
    task = asyncio.create_task(handler(_ctx()))
    await asyncio.wait_for(started.wait(), timeout=5)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        decision = await asyncio.wait_for(task, timeout=6)
        assert decision.outcome == HookOutcome.CONTINUE
        assert any("timed out" in r.message and "deadline" in r.message for r in caplog.records)
    assert len(children) == 1
    assert not _pid_alive(children[0])


@pytest.mark.asyncio
async def test_shell_receives_sdk_context_and_minimal_environment(monkeypatch, hook_command):
    monkeypatch.setenv("MAGI_TEST_PARENT_VALUE", "private")
    script = (
        "import json,os,sys; data=json.load(sys.stdin); "
        "assert 'MAGI_TEST_PARENT_VALUE' not in os.environ; "
        "print(json.dumps(dict(outcome='inject_context', additional_context=data['arguments']['command'])))"
    )
    command = hook_command(script)
    decision = await build_shell_hook_handler(command=command, source="context")(_ctx())
    assert decision.outcome == HookOutcome.INJECT_CONTEXT
    assert decision.additional_context == "echo hi"


@pytest.mark.asyncio
async def test_exit_denial_cannot_be_overridden_by_json(hook_command):
    command = hook_command("""print('{"outcome":"continue"}'); exit(2)""")
    decision = await build_shell_hook_handler(command=command)(_ctx())
    assert decision.outcome == HookOutcome.DENY


@pytest.mark.asyncio
async def test_unknown_exit_code_logs_and_continues(caplog, hook_command):
    handler = build_shell_hook_handler(
        command=hook_command("import sys; sys.stderr.write('secret-stderr'); sys.exit(3)"), source="unknown-exit"
    )
    with caplog.at_level(logging.WARNING, logger="magi.hooks.shell_handler"):
        decision = await handler(_ctx())
    assert decision.outcome == HookOutcome.CONTINUE
    warnings = [
        r.message
        for r in caplog.records
        if r.name == "magi.hooks.shell_handler" and r.levelno == logging.WARNING
    ]
    assert warnings == [
        "Shell hook failed code=3 source=unknown-exit stderr_bytes=13"
    ]
    assert "secret-stderr" not in caplog.text
