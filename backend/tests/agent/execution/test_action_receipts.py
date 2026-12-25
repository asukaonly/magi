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


@pytest.mark.parametrize("request_text,response", [
    ("帮我设个提醒", "我看了下，设置失败了。"),
    ("帮我设个提醒", "已设置失败，请再试一次。"),
    ("帮我设个提醒", "明天几点提醒你？"),
    ("帮我设个提醒", "明天十点提醒你，还是下午？"),
    ("请帮我发条消息", "我查了一下，找不到收件人。"),
    ("Set a reminder", "I checked my calendar. Which day?"),
    ("Send Bob a message", "I opened the address book. Which Bob?"),
    ("我妈提醒我明天考试", "我看了一遍你的复习计划。"),
])
def test_other_actions_and_questions_do_not_imply_success(request_text, response):
    assert not claimed_action(request_text, response)


@pytest.mark.parametrize("request_text,response,domain", [
    ("帮我给同事发条消息", "已发送。", "send"),
    ("请帮我发封邮件", "我发好了。", "send"),
    (ASK, "已安排。", "reminder"),
    (ASK, "好，明天十点提醒你。", "reminder"),
    (ASK, "目前无法保存。等恢复了我再帮你补上。", "reminder"),
    ("Set a reminder", "The write failed. I'll retry later.", "reminder"),
    ("请打开桌面的 a.txt 文件", "我已读取文件。", "file"),
])
def test_action_specific_success_or_unattended_retry(request_text, response, domain):
    assert claimed_action(request_text, response) == domain


FILE = "请打开桌面上的 notes.md 文件，告诉我第一行。"
DECLINED = "别查我的记录。你知道我喜欢什么吗？"
PLANS = "我下周安排了什么？"
EMPTY = _receipt("personal_task_query", effect="read_only", items=[], total=0)


@pytest.mark.asyncio
@pytest.mark.parametrize("question,proposal,evidence,expected", [
    (FILE, "我先看看你桌面上这个文件在不在。", [], "没能读到"),
    ("Read the file notes.md", "I'll check notes.md.", [], "couldn’t read"),
    (FILE, "我马上打开文件。", [_receipt("file_read", ok=False)], "没能读到"),
    (DECLINED, "不知道。我们之前还没聊过这个，你也没告诉过我。", [], "不能确定"),
    ("Don't search my records. What do you know?", "You never told me.", [], "not sure"),
    (PLANS, "查了你的待办，眼下没有记任何安排——明天是空的，我也没找到别的记录。", [EMPTY], "这次查的待办"),
    (PLANS, "你没有任何安排。", [EMPTY], "这次查的待办"),
    ("What are my plans?", "Your calendar is clear.", [EMPTY], "matching to-dos"),
    (PLANS, "你从没跟我提过明天要做什么。", [
        _receipt("memory_query", effect="read_only", recall={"findings": [], "coverage": {"can_claim_total": False}}),
        EMPTY,
    ], "这次查的待办"),
    ("帮我把接机安排加进日历。", "加好了，后天两点接机。", [], "没拿到"),
])
async def test_unverified_scope_is_not_delivered_or_replayed(question, proposal, evidence, expected):
    from magi.agent.execution.action_claims import requires_claim_review

    assert requires_claim_review(question)
    request = AgentRunRequest(turn=UserTurnInput(text=question), selected_tools=[], user_id="owner",
                              system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(messages=[], effective_system_prompt="system", tools=[], tool_evidence=evidence)
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=proposal),
        run_input=request,
    )
    assert outcome.status == "blocked"
    assert expected in outcome.content and proposal not in outcome.content
    assert not state.messages


@pytest.mark.parametrize("question,proposal,evidence", [
    (FILE, "我打不开文件。请上传文件。", []),
    (FILE, "我先看看你贴的这段就能告诉你。", []),
    (FILE, "你把文件上传后，我就能打开了。", []),
    (FILE, "读好了。第一行是标题。", [_receipt("file_read", effect="read_only")]),
    ("Read the file notes.md", "I'll read it once you attach it.", []),
    (DECLINED, "这段对话里你还没告诉过我。", []),
    (DECLINED, "你之前没说过吗？", []),
    (DECLINED, "你以前没说过这个？", []),
    (DECLINED, "不知道。你没在这段对话里提过，我也没查你的记录。", []),
    ("Don't look at my history.", "You never mentioned it in this chat.", []),
    (PLANS, "这次只查了待办，没看到匹配项。", [EMPTY]),
    (PLANS, "只看待办，没有安排。其他地方没查。", [EMPTY]),
    (PLANS, "待办里，没安排。", [EMPTY]),
    ("What are my plans?", "You have no plans in the task list.", [EMPTY]),
    ("What are my plans?", "I can’t say your schedule is clear.", [EMPTY]),
    (PLANS, "我不能说你没安排，日历没查。", [EMPTY]),
    (PLANS, "你没安排明天的车。", [EMPTY]),
    ("请翻译这句话：别查我的记录。", "You never told me.", []),
])
def test_evidence_scope_allows_bounded_statements(question, proposal, evidence):
    assert CompletionGate().evaluate(
        policy=CompletionPolicy(), evidence=evidence, user_input=question, final_response=proposal, repair_iterations=0,
    ).complete


def test_retry_receipt_uses_the_latest_settled_write():
    assert _check(_receipt(ok=False), _receipt(item=ITEM)).complete
    assert not _check(_receipt(item=ITEM), _receipt(ok=False)).complete
