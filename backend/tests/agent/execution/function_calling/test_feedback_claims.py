from types import SimpleNamespace

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.task_agents.handlers.contracts import ChatReplyContext
from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import RunControl, null_run_control


@pytest.mark.parametrize(("scope", "message", "proposal"), [
    ("turn", "请原文回复这句台词。", "行，记下了。材料放这里。"),
    ("relationship", "Write the opening line of the letter.", "Noted. The team can go home."),
    ("user", "改成第一人称，保留两句。", "我记住了。\n下次你来点菜。"),
])
@pytest.mark.asyncio
async def test_feedback_scope_does_not_rewrite_or_buffer_authored_text(scope, message, proposal):
    class Runner(FunctionCallingLoopRunner):
        async def _run_active(
            self, state: FunctionCallingStepState, *, run_input: AgentRunRequest, control: RunControl,
        ):
            assert not state.hold_answer
            return await self._evaluate_proposed_final(
                state=state, run_input=run_input,
                step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=proposal),
            )

    runner = Runner(SimpleNamespace(
        build_step_state=lambda **_: FunctionCallingStepState(instructions=RunInstructions(message), messages=[], effective_system_prompt="", tools=[]),
    ))
    request = AgentRunRequest(
        turn=UserTurnInput(text=message), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[], user_id="u", reply_context=ChatReplyContext(
            message_id="m", role="assistant", content_excerpt="Try again.",
            is_explicit_reply=True, references_prior_turn=False,
            structured_payload={"reply_feedback_scope": scope},
        ),
    )
    outcome = await runner.run(request, control=null_run_control())
    assert outcome.content == proposal
    assert not outcome.streaming_held
