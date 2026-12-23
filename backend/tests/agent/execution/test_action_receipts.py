"""Direct action claims require a matching, settled receipt in this run."""

from __future__ import annotations

import pytest

from magi.agent.execution.action_claims import claimed_action
from magi.agent.execution.completion_gate import CompletionGate
from magi.agent.execution.completion_policy import CompletionPolicy
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.step_models import FunctionCallingStepOutcome, FunctionCallingStepState
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT

ASK = "帮我设个明天上午十点给外婆打电话的提醒，设好了就告诉我。"
CLAIM = "好，我这就帮你设。\n设好了，明天上午十点，给外婆打电话。"
ITEM = dict(id="one", status="active", remind_at="2031-01-01T10:00:00+08:00",
            reminder_revision=1, reminder_synced_revision=1)


def _receipt(tool="personal_task_update", *, ok=True, effect="external_write", **result):
    return ToolExecutionEvidence(tool_name=tool, success=ok, effect_class=effect,
                                 replay_policy="reconcilable", result=result)


def _check(*evidence):
    return CompletionGate().evaluate(
        policy=CompletionPolicy(), evidence=list(evidence), repair_iterations=0, user_input=ASK, final_response=CLAIM
    )


@pytest.mark.parametrize("evidence", [
    [], [_receipt(ok=False)], [_receipt("current_time", effect="read_only")],
    [_receipt("personal_task_query", item=ITEM)], [_receipt(item={**ITEM, "remind_at": None})],
    [_receipt(item=ITEM, reminders_pending=True)], [_receipt(item={**ITEM, "reminder_synced_revision": 0})],
    [_receipt(item=ITEM), _receipt(item={**ITEM, "status": "cancelled"})],
    [_receipt("schedule", schedule={"schedule_id": "a", "enabled": True}, effect="read_only")],
])
def test_rejects_unconfirmed_claim(evidence):
    assert _check(*evidence).reason_code == "missing_action_receipt"


def test_accepts_confirmed_reminder():
    assert _check(_receipt(item=ITEM)).complete
    assert _check(_receipt("schedule", schedule={"schedule_id": "x", "enabled": True})).complete


@pytest.mark.parametrize("ask,answer", [
    (ASK, "我这边没法帮你设提醒。"),
    (ASK, "想定在几点？"),
    ("写一条短信提醒我爸", "已发送。"),
    ("今天下雨了", "我看了半天，雨还没停。"),
    ("Translate “remind me tomorrow”", "Done."),
    ("Set an alarm", "I haven't set an alarm."),
    ("帮我设个提醒", "你可以对手机说：“提醒我去开会”。"),
])
def test_preserve_nonclaims(ask, answer):
    assert not claimed_action(ask, answer)


@pytest.mark.asyncio
async def test_failure_never_appends_the_unverified_proposal_as_partial_work():
    request = AgentRunRequest(turn=UserTurnInput(text=ASK), selected_tools=[], user_id="owner",
                              system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(messages=[], effective_system_prompt="system", tools=[])
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=CLAIM),
        run_input=request,
    )
    assert outcome.status == "blocked"
    assert "没拿到" in outcome.content and "设好了" not in outcome.content
