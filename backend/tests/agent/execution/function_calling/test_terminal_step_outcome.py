"""Only accepted model answers may publish response assets."""

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling.responses import terminal_step_outcome
from magi.agent.execution.function_calling.step_models import FunctionCallingStepOutcome, FunctionCallingStepState


@pytest.mark.parametrize("status", ["completed", "cancelled", "blocked", "failed"])
def test_projection_selects_assets_and_text_only_for_the_final_state(status):
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[], tools=[], effective_system_prompt="",
        tool_failures=[{"code": "retry"}], chat_attachments=[{"asset": "file"}],
        message_payload={"pending": True}, latest_context_usage={"tokens": 19},
    )
    step = FunctionCallingStepOutcome(
        status=status, iteration=11, content="text", failure_reason="stop", error_text="error",
    )
    result = terminal_step_outcome(state, step)
    assert result.status == status and result.iterations == 11
    assert result.tool_failures == state.tool_failures
    assert result.content == ("text" if status in {"completed", "blocked"} else "")
    assert result.error_text == ("error" if status == "failed" else None)
    assert result.failure_reason == ("stop" if status in {"failed", "blocked"} else None)
    assert result.attachments == (state.chat_attachments if status == "completed" else [])
    assert result.message_payload == (state.message_payload if status == "completed" else {})
    assert result.context_usage == (state.latest_context_usage if status == "completed" else None)
