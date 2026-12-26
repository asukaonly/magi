"""Tests for the host-owned, per-call worker dialogue snapshot."""

from types import SimpleNamespace

import pytest

from magi.agent.execution.function_calling.tool_execution import _parent_dialogue
from magi.agent.workers.worker_launch import _resolve_worker_start_spec
from magi.tools.schema import ToolExecutionContext


class TestParentDialogue:
    def test_basic_messages(self) -> None:
        messages = [
            {"role": "user", "content": "hello world"},
            {"role": "assistant", "content": "hi there"},
        ]
        summary = _parent_dialogue(messages)
        assert "hello world" in summary
        assert "hi there" in summary

    def test_truncates_long_context(self) -> None:
        # Build messages that exceed _PARENT_CONTEXT_MAX_CHARS
        messages = [
            {
                "role": "user",
                "content": f"message-{index}-start:" + "x" * 2000 + f":message-{index}-end",
            }
            for index in range(20)
        ]
        summary = _parent_dialogue(messages)
        assert len(summary) <= 12_000
        assert "message-19-start:" in summary
        assert ":message-19-end" in summary
        assert "message-0-start:" not in summary
        assert summary.index("message-18-start:") < summary.index("message-19-start:")

    def test_respects_max_messages(self) -> None:
        messages = [
            {"role": "user", "content": f"message {i}"}
            for i in range(40)
        ]
        summary = _parent_dialogue(messages)
        # Should contain recent messages, not the earliest ones
        assert "message 39" in summary
        # First messages should be omitted (we only keep last 20)
        assert "message 0" not in summary

    def test_excludes_runtime_layers_tool_material_and_images(self) -> None:
        messages = [
            {"role": "system", "content": "private"},
            {"role": "user", "content": [{"type": "text", "text": "request"}, {"type": "image", "data": "private"}]},
            {"role": "assistant", "content": "private", "tool_calls": [{"id": "read"}]},
            {"role": "tool", "content": "private"},
        ]
        snapshot = _parent_dialogue(messages)
        messages[1]["content"][0]["text"] = "mutated"
        assert snapshot == "user: request"


@pytest.mark.parametrize("inherit", [False, True, "false", None])
def test_worker_only_inherits_the_host_snapshot_by_explicit_request(inherit) -> None:
    context = ToolExecutionContext(agent_id="main", parent_dialogue="user: trusted", env_vars={
        "user_id": "owner", "session_id": "session", "run_id": "run",
    })
    assert "trusted" not in str(context.model_dump()) and "trusted" not in repr(context)
    spec = _resolve_worker_start_spec(
        SimpleNamespace(),
        {"description": "Inspect", "prompt": "Inspect", "inherit_context": inherit, "parent_context_summary": "forged"},
        context,
    )
    assert spec.parent_context_summary == ("user: trusted" if inherit is True else "")
