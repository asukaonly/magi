from types import SimpleNamespace

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.feedback_claims import requires_feedback_review, without_feedback_promises
from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import RunControl, null_run_control
from magi.i18n import language_context


def _target(scope: str, role: str = "assistant", explicit: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        role=role, is_explicit_reply=explicit, structured_payload={"reply_feedback_scope": scope},
    )


@pytest.mark.parametrize("scope", ["turn", "relationship", "user", "unknown"])
@pytest.mark.asyncio
async def test_review_feedback_before_publishing(scope: str) -> None:
    class Runner(FunctionCallingLoopRunner):
        async def _run_active(
            self, state: FunctionCallingStepState, *, run_input: AgentRunRequest, control: RunControl,
        ):
            assert state.hold_answer is guarded
            return await self._evaluate_proposed_final(
                state=state, run_input=run_input,
                step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=proposal),
            )

    runner = Runner(SimpleNamespace(
        build_step_state=lambda **_: FunctionCallingStepState(instructions=RunInstructions("先听我讲。"), messages=[], effective_system_prompt="", tools=[]),
    ))
    request = AgentRunRequest(
        turn=UserTurnInput(text="先听我讲。"), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[], user_id="u", reply_context=_target(scope),
    )
    guarded = scope != "unknown"
    actual = "那这个会总结会，是真打算去开啊？"
    proposal = "行，记下了。以后先陪你骂两句，你开口要主意了我再上。\n\n" + actual
    outcome = await runner.run(request, control=null_run_control())
    assert outcome.content == (actual if guarded else proposal)
    assert outcome.streaming_held is guarded


@pytest.mark.parametrize("target", [None, _target("turn", "user"), _target("user", explicit=False)])
def test_unverified_feedback_context(target: object) -> None:
    assert not requires_feedback_review(target)


@pytest.mark.parametrize("content", [
    "你说的「行，记下了。」是这个意思吗？", "我没记住。", "行，记下了？",
    "下次我就戴猫耳来。", "我记住了这个笑话。", "Not saved.", "I'll remember the cat.",
    "行，下次我跟你去开会。", "好，下次我就戴猫耳来。", "行，下次我先把那块地砖抓起来审问，它凭什么绊你。",
    "Okay, next time I will wear cat ears.", "他说。记住了。", "  刚才是我起哄了。", "行，先听你的。",
])
def test_preserve_unrelated_content(content: str) -> None:
    assert without_feedback_promises(content) == content


@pytest.mark.parametrize("prefix", [
    "行，记住了。‖", "行，这账我记下了。\n", "行，收到。下次先跟你一块儿骂痛快了再说别的。\n\n",
    "好，记住了，以后不跟着别人损你。", "Got it, I'll keep that in mind. ", "I've saved your preference. ",
])
def test_preserve_original_followup(prefix: str) -> None:
    rest = "这会怎么开出续集了？‖ 还没完？"
    assert without_feedback_promises(prefix + rest) == rest


def test_empty_acknowledgement_uses_localized_copy() -> None:
    with language_context("zh-CN"):
        assert without_feedback_promises("行，记下了。") == "嗯，听到了。"
    with language_context("en"):
        assert without_feedback_promises("Noted.") == "I hear you."
