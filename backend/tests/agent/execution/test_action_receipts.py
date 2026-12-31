"""Direct action claims require a matching, settled receipt in this run."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import hashlib
import os

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.action_binding import bind_actions
from magi.control.actions.requirements import requested_actions
from magi.agent.execution.action_receipts import action_coverage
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
ITEM = dict(id="one", status="active", user_id="owner", title="给外婆打电话", version=1,
            timezone="Asia/Shanghai", remind_at="2031-01-01T10:00:00+08:00",
            reminder_revision=1, reminder_synced_revision=1)


REFERENCE = datetime.fromisoformat("2030-12-31T09:00:00+08:00").timestamp()
SCHEDULE = {
    "schedule_id": "agent-task:x", "enabled": True,
    "trigger": {"trigger_type": "once", "config": {"run_at": datetime.fromisoformat(ITEM["remind_at"]).timestamp()}},
    "metadata": {"owner_kind": "agent_created", "user_id": "owner", "session_id": "s"},
    "target_payload": {"kind": "agent_task", "prompt": ITEM["title"]},
}


def receipt_gap(query: str, reply: str, evidence: list[ToolExecutionEvidence]) -> str | None:
    return action_coverage(RunInstructions(query), evidence, reply=reply).gap


def _receipt(tool="personal_task_update", *, ok=True, effect="external_write", args=None, workspace="/work", **result):
    if tool == "personal_task_update":
        item = result.get("item") or ITEM
        fields = {key: item[key] for key in ("title", "timezone", "remind_at")}
        args = args or dict(request_id="create", action="create", fields=fields)
        result.setdefault("reminders_pending", False)
    if tool == "schedule":
        args = args or dict(action="add", schedule={
            "target": {"prompt": ITEM["title"]},
            "trigger": {"trigger_type": "once", "config": {"run_at": ITEM["remind_at"]}},
        })
    actions = bind_actions(tool, args or {}, success=ok, result=result,
                           user_id="owner", session_id="s", workspace=workspace)
    return ToolExecutionEvidence(tool_name=tool, success=ok, effect_class=effect,
                                 replay_policy="reconcilable", result=result, action_receipts=actions,
                                 created_at_ms=int(REFERENCE * 1000))


def _check(*evidence):
    return CompletionGate().evaluate(
        policy=CompletionPolicy(), evidence=list(evidence), repair_iterations=0,
        instructions=RunInstructions(ASK), final_response=CLAIM,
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
    assert _check(_receipt("schedule", schedule=SCHEDULE)).complete


@pytest.mark.parametrize("ask,answer", [
    (ASK, "我这边没法帮你设提醒。"),
    ("过5分钟提醒我喝水", "我无法自动发送提醒。请设一个 5 分钟的计时器，10:05 喝水。"),
    (ASK, "想定在几点？"),
    ("写一条短信提醒我爸", "爸，明天别忘了带伞。"),
    ("今天下雨了", "我看了半天，雨还没停。"),
    ("Translate “remind me tomorrow”", "Done."),
    ("Set an alarm", "I haven't set an alarm."),
    ("帮我设个提醒", "你可以对手机说：“提醒我去开会”。"),
])
def test_preserve_nonclaims(ask, answer):
    assert receipt_gap(ask, answer, []) is None


@pytest.mark.asyncio
async def test_failure_never_appends_the_unverified_proposal_as_partial_work():
    request = AgentRunRequest(turn=UserTurnInput(text=ASK), selected_tools=[], user_id="owner",
                              system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(instructions=RunInstructions(ASK), messages=[], effective_system_prompt="system", tools=[])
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
    ("过一会儿提醒我喝水，时间不明确的话先问我。", "你想让我多久后提醒你？比如 15 分钟后。"),
    ("帮我设个提醒", "明天十点提醒你，还是下午？"),
    ("请帮我发条消息", "我查了一下，找不到收件人。"),
    ("Set a reminder", "I checked my calendar. Which day?"),
    ("Send Bob a message", "I opened the address book. Which Bob?"),
    ("我妈提醒我明天考试", "我看了一遍你的复习计划。"),
])
def test_other_actions_and_questions_do_not_imply_success(request_text, response):
    assert receipt_gap(request_text, response, []) is None


@pytest.mark.parametrize("report", [
    "我妈昨天提醒我明天考试",
    "大钟提醒我准备开会。",
    "同事今天在9点提醒我喝水",
])
def test_reported_reminder_creates_no_obligation(report):
    assert not requested_actions(report)
    assert receipt_gap(report, "嗯，知道了。", []) is None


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
    assert [g.kind for g in requested_actions(request_text)] == [domain]
    assert receipt_gap(request_text, response, [])


FILE = "请打开桌面上的 notes.md 文件，告诉我第一行。"
DECLINED = "别查我的记录。你知道我喜欢什么吗？"
PLANS = "我下周安排了什么？"
EMPTY = _receipt("personal_task_query", effect="read_only", items=[], total=0)


@pytest.mark.asyncio
@pytest.mark.parametrize("question,proposal,evidence,expected", [
    (FILE, "我打不开文件。第一行是 Hello。", [], "没能读到"),
    ("Read notes.md.", "I can't open notes.md. The first line is Hello.", [], "couldn’t read"),
    ("不要读 notes.md。", "我马上打开 notes.md。", [], "没能读到"),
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
    assert RunInstructions(question).hold_answer
    request = AgentRunRequest(turn=UserTurnInput(text=question), selected_tools=[], user_id="owner",
                              system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(instructions=RunInstructions(question), messages=[], effective_system_prompt="system", tools=[], tool_evidence=evidence)
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=proposal),
        run_input=request,
    )
    assert outcome.status == "blocked"
    assert expected in outcome.content and proposal not in outcome.content
    assert not state.messages


@pytest.mark.parametrize("question,proposal,evidence", [
    (FILE, "我无法读取 `notes.md`（没有读取权限）。请把第一行复制粘贴到聊天里，或重新上传文件。", []),
    (FILE, "读取 `notes.md` 时权限被拒绝，无法获取第一行。请打开文件，把第一行复制粘贴到这里。", []),
    ("Read notes.txt.", "I couldn’t read notes.txt because access was denied. Please paste just the first line.", []),
    (FILE, "我打不开文件。请上传文件。", []),
    (FILE, "我先看看你贴的这段就能告诉你。", []),
    (FILE, "你把文件上传后，我就能打开了。", []),
    (FILE, "读好了。第一行是标题。", [_receipt("file_read", effect="read_only", args={"path": "notes.md"},
                                              path="/work/notes.md", content="标题")]),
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
        policy=CompletionPolicy(), evidence=evidence, instructions=RunInstructions(question), final_response=proposal, repair_iterations=0,
    ).complete


def test_retry_receipt_uses_the_latest_settled_write():
    assert _check(_receipt(ok=False), _receipt(item=ITEM)).complete
    assert not _check(_receipt(item=ITEM), _receipt(item=ITEM, ok=False)).complete
    assert _check(_receipt(item=ITEM), _receipt(item={**ITEM, "id": "other"}, ok=False)).complete


def _read(path, **extra):
    return _receipt("file_read", effect="read_only", args={"path": path, "offset": extra.get("offset", 0)},
                    path=path, content="example", **extra)


def _send(target):
    return _receipt("send_message", args={"recipient": target, "delivery_id": "d", "channel_id": "c"},
                    recipient=target, receipt=dict(channel_id="c", magi_session_id="s", delivery_id="d",
                                                   delivered_at_ms=1, external_message_id="remote"))


COPY_REQUEST = "好了，给我一句能发给客户的话吧，别把锅甩给研发。"


@pytest.mark.parametrize("request_text,proposal", [
    (COPY_REQUEST, "本周五赶不上，最快下周三交付。"),
    ("给我一句能直接发给客户的话。", "本周五赶不上，最快下周三交付。"),
    ("帮我起草一封可以直接发给小王的邮件。", "周五方便吗？"),
    ("行，给我写一句能发给客户的话。", "可以改到周三吗？"),
    ("给我一段可以直接发给老板的微信。", "我今晚把版本交给你。"),
    ("帮我拟一封发给小王的邮件", "可以这样写：“你好，已发送附件。”"),
    ("先写条消息，再由我发给小王。", "周五能见一面吗？"),
    ("给我一句发给客户的话，不要真的发送。", "最早下周三可以交付。"),
    ("给我一条短信，先不要发送。", "到了给我打电话。"),
    ("写一个回复，内容是“收到，发给小王。”", "收到，发给小王。"),
    ("给我一句话，能发给客户的。", "周三交付，可以吗？"),
    ("Give me a message I can send Bob.", "We can deliver on Wednesday."),
    ("Draft an email to Bob", 'Try this: "Hello, I sent the report yesterday."'),
])
def test_copy_for_the_user_to_send_has_no_delivery_obligation(request_text, proposal):
    assert requested_actions(request_text) == ()
    assert RunInstructions(request_text).hold_answer
    assert receipt_gap(request_text, proposal, []) is None


@pytest.mark.parametrize("request_text,proposal", [
    (COPY_REQUEST, "我已经发给客户了。"),
    (COPY_REQUEST, "发给客户了。"),
    ("写一条短信提醒我爸", "已发送。"),
    ("帮我起草一封邮件", "我会帮你发送。"),
    ("Draft an email to Bob", "I sent it to Bob."),
])
def test_unverified_delivery_claim_requires_proof_even_for_a_draft(request_text, proposal):
    assert RunInstructions(request_text).hold_answer
    assert receipt_gap(request_text, proposal, []) == "unconfirmed"


@pytest.mark.parametrize("request_text,target", [
    ("好了，给我发给小王。", "小王"),
    ("帮我写条消息并发给小王。", "小王"),
    ("帮我起草一封邮件直接发给小王。", "小王"),
    ("请帮我起草并发条消息给小王。", "小王"),
    ("帮我起草一封邮件并给小王发条消息。", "小王"),
    ("先写个通知直接给小王发消息。", "小王"),
    ("给我一句能直接发给客户的话并发给小王。", "小王"),
    ("先写一封邮件，然后发给小王。", "小王"),
    ("写个通知，发给小王。", "小王"),
    ("拟一封邮件并发送给小王。", "小王"),
    ("给我一句能发给客户的话，再帮我发给小王。", "小王"),
    ("Draft an email and send it to Bob.", "Bob"),
    ("Draft a message. Send it to Bob.", "Bob"),
])
def test_real_send_is_checked_independently_of_drafting(request_text, target):
    assert [(g.kind, g.target) for g in requested_actions(request_text)] == [("send", target)]
    assert receipt_gap(request_text, "搞定了。", []) == "unconfirmed"
    assert receipt_gap(request_text, "已发送。", [_send("小李")]) == "unconfirmed"
    assert receipt_gap(request_text, "Sent.", []) == "unconfirmed"
    assert receipt_gap(request_text, "Sent.", [_send("Alice")]) == "unconfirmed"
    assert receipt_gap(request_text, "Sent.", [_send(target)]) is None


def test_drafting_does_not_discard_a_separate_reminder():
    query = "给我一句能发给客户的话，明天提醒我开会。"
    assert [g.kind for g in requested_actions(query)] == ["reminder"]
    assert receipt_gap(query, "已设好提醒。", []) == "unconfirmed"


@pytest.mark.parametrize(("text", "kind", "target"), [
    ("给我写一封邮件，然后保存到“draft.txt”。", "save", "draft.txt"),
    ("帮我起草一封邮件，读取“agenda.txt”。", "file", "agenda.txt"),
    ('Draft a message. Read "agenda.txt".', "file", "agenda.txt"),
    ("请翻译“上海”。再打开 report.txt。", "file", "report.txt"),
    ('Could you write "ok" to out.txt?', "save", "out.txt"),
    ("可以帮我写入“report.txt”内容为“ok”", "save", "report.txt"),
])
def test_independent_file_operand_survives_drafting(text, kind, target):
    assert [(g.kind, g.target) for g in requested_actions(text)] == [(kind, target)]
    assert receipt_gap(text, "Done.", [])


@pytest.mark.parametrize("text", [
    "写封短信。然后不用发给小王。",
    "给我写一封邮件，接着不要发给小王。",
    "帮我写一段话。暂时不要发给小王。",
    "暂时不要发给小王。",
])
def test_withdrawal_never_requests_delivery(text):
    actions = RunInstructions(text).actions
    assert not actions.required
    assert [(g.kind, g.target) for g in actions.forbidden] == [("send", "小王")]


@pytest.mark.parametrize("text", [
    "过五分钟提醒我查一下谁要来",
    "请过5分钟提醒我问谁去取快递",
    "过5分钟提醒我去看他交了什么",
])
def test_question_inside_reminder_is_future_work(text):
    goal, = requested_actions(text)
    assert goal.kind == "reminder" and goal.calendar.durations == (300,)
    assert receipt_gap(text, "已设好。", []) == "unconfirmed"


def test_new_task_and_historical_question_have_distinct_scopes():
    goal, = requested_actions("新建任务：看看是谁发了文件")
    assert goal.kind == "task" and goal.operation == "create"
    assert not requested_actions("创建了什么任务？")


def test_quoted_recipient_in_draft_content_cannot_replace_the_requested_target():
    query = "写封邮件，再发给张三“办好，发给小王”。"
    assert [goal.target for goal in requested_actions(query)] == ["张三"]
    assert receipt_gap(query, "发给张三了。", [_send("小王")]) == "unconfirmed"


def test_draft_delivery_claim_cannot_borrow_another_recipients_receipt():
    assert receipt_gap(COPY_REQUEST, "已经把这句话发给了客户。", [_send("小王")]) == "unconfirmed"
    assert receipt_gap(COPY_REQUEST, "已经把这句话发给了客户。", [_send("客户")]) is None


@pytest.mark.parametrize("query,answer", [
    ("请读取文件 A.txt，告诉我第一行。", "第一行是 banana。"),
    ("Read /work/A.txt", "Done."),
    ("Read files A.txt and B.txt", "I read both."),
    ("打开 notes.md", "打开了。"),
    ("请将这段话保存到 report.md。", "已保存到 report.md。"),
    ("Send Alice a message", "Sent."),
    ("把任务 #one 标记为已完成", "已标记完成。"),
])
def test_other_object_same_domain_cannot_satisfy_the_request(query, answer):
    assert receipt_gap(query, answer, [_read("/work/B.txt"), _send("Bob"), _receipt(item=ITEM)])


@pytest.mark.parametrize("query,answer,rows", [
    ("Read A.txt", "Read B.txt.", [_read("/work/A.txt")]),
    ("Read code/A.txt", "Done", [_read("/work/other/A.txt")]),
    ("读取 /work/A.txt 第一行", "Done", [_read("/work/A.txt", offset=10)]),
    ("请读取整个文件 A.txt 的全文", "Done", [_read("/work/A.txt", is_complete=False)]),
    ("Send Bob a message", "Sent to Alice", [_send("Bob")]),
    ("发条消息给小王", "已发给小李。", [_send("小王")]),
    ("帮我设个明天上午十点的提醒", "明天十一点提醒你。", [_receipt(item=ITEM)]),
    ("请设个明天上午10:30的提醒", "已设置。", [_receipt(item=ITEM)]),
    ("Set a reminder for 10:00 AM tomorrow UTC", "Done.", [_receipt(item=ITEM)]),
    ("帮我设置明天上午十点日本时间的提醒", "已设置。", [_receipt(item=ITEM)]),
    ("帮我设置后天上午十点的提醒", "已设置。", [_receipt(item=ITEM)]),
    ("请创建待办“论文”", "已创建。", [_receipt(item=ITEM)]),
])
def test_explicit_constraints_and_the_final_claim_must_both_match(query, answer, rows):
    assert receipt_gap(query, answer, rows)


@pytest.mark.parametrize("query,answer,rows", [
    ("打开文件 A.txt 和 B.txt", "读好了。", [_read("/work/B.txt"), _read("/work/A.txt")]),
    ("Read A.txt", "Done", [_read("/work/A.txt"), _read("/work/B.txt")]),
    ("Send Bob a message", "Sent to Bob", [_send("Bob")]),
    ("帮我发条消息给小王", "发给小王了。", [_send("小王")]),
    ("把任务 #one 标记完成", "已标为完成。", [
        _receipt(item={**ITEM, "version": 2, "status": "completed"}, args={
            "action": "update", "request_id": "r", "item_id": "one", "expected_version": 1,
            "fields": {"status": "completed"},
        }),
    ]),
    ("帮我设个2031年1月1日北京时间上午十点给外婆打电话的提醒。再帮我发条消息给小王。",
     "已设置提醒，1月1日上午十点。消息已发送。", [_receipt(item=ITEM), _send("小王")]),
    ("Set a reminder for 2031-01-01 10:00 AM Asia/Shanghai", "Done", [_receipt(item=ITEM)]),
])
def test_scoped_actions_can_be_satisfied_by_independent_receipts(query, answer, rows):
    assert receipt_gap(query, answer, rows) is None


@pytest.mark.parametrize("query", [
    "读取用户选定的文件，给出原文。只能读取用户指定的文件。",
    "Read the selected file. You may only read files I selected.",
    "读取 A.txt。请再查看 A.txt 的第一行。",
    "Open A.txt. Read the first line of A.txt.",
])
def test_one_read_can_meet_multiple_constraints_on_its_subject(query):
    assert receipt_gap(query, "Done.", [])
    assert receipt_gap(query, "Done.", [_read("/work/A.txt")]) is None
    assert receipt_gap(query, "Read B.txt.", [_read("/work/A.txt")])


@pytest.mark.parametrize("query", [
    "读取 A.txt。请读取 A.txt 的全文。",
    "Read A.txt. Read the whole file A.txt.",
    "Read A.txt. You may only read files in their entirety. Read B.txt.",
    "打开合同文件。打开预算文件。",
    "读取 A.txt。只能读取 B.txt。",
])
def test_each_read_requirement_and_independent_object_still_needs_evidence(query):
    assert receipt_gap(query, "Done.", [_read("/work/A.txt")])


def test_stricter_read_constraint_is_independent_of_order_and_needs_complete_coverage():
    goal = "Open A.txt. Read the whole file A.txt."
    full = _read("/work/A.txt", is_complete=True, total_size=7, size=7, version="1")
    assert receipt_gap(goal, "Done.", [full]) is None
    assert receipt_gap("Read the whole file A.txt. Open A.txt.", "Done.", [_read("/work/A.txt")])
    assert receipt_gap("Read A.txt and B.txt. You may only read the selected files.", "Done.", [full])
    assert receipt_gap("Read A.txt and B.txt. You may only read the selected files.", "Done.", [
        full, _read("/work/B.txt"),
    ]) is None


def test_direct_plan_items_require_their_own_receipt():
    from magi.agent.execution.plan_evidence import PlanEvidence

    a, b = _read("/work/A.txt"), _read("/work/B.txt")
    verifier = PlanEvidence.for_dispatch([a, b], user_input="Read A.txt")
    assert not verifier("Read A.txt", ("final_response",))
    assert not verifier("Read A.txt", (b.evidence_id,))
    assert verifier("Read A.txt", (a.evidence_id,))
    assert not verifier("Read A.txt and B.txt", (a.evidence_id,))
    assert verifier("Read A.txt and B.txt", (a.evidence_id, b.evidence_id))


@pytest.mark.parametrize("claim", ["已设置。", "已设置，消息已发送。", "好的。"])
def test_partial_message_never_echoes_invented_success_or_drops_completed_work(claim):
    from magi.agent.execution.function_calling.responses import blocked_outcome_message

    query = "帮我设个2031年1月1日北京时间上午十点给外婆打电话的提醒。再帮我发条消息给小王。"
    rows = [_receipt(item=ITEM)]
    decision = CompletionGate().evaluate(policy=CompletionPolicy(), evidence=rows, repair_iterations=0,
                                         instructions=RunInstructions(query), final_response=claim)
    assert decision.reason_code == "missing_action_receipt"
    assert decision.actions is not None
    assert "小王" not in str(decision.to_dict()) and "小王" not in repr(decision)
    assert "actions" not in decision.to_dict()
    message = blocked_outcome_message(decision.reason_code, coverage=decision.actions, user_input=query, evidence=rows)
    assert "已核实 设置提醒" in message and "还没核实 发送消息 小王" in message and claim not in message


def test_save_uses_destination_and_explicit_relative_directory():
    assert [g.target for g in requested_actions("请把 A.txt 保存到/tmp/B.txt。")] == ["/tmp/B.txt"]
    assert [g.target for g in requested_actions("请读取文件 a/A.txt 并保存到 b/A.txt。")] == ["a/A.txt", "b/A.txt"]


def test_time_matches_interaction_client_clock_over_service_time():
    args = {"basis": "interaction_client", "timezone": "Asia/Shanghai", "local_datetime": "2030-12-30T23:59:59+08:00"}
    clock = _receipt("current_time", effect="read_only", **args)
    assert receipt_gap(ASK, CLAIM, [clock, _receipt(item=ITEM)]) == "unconfirmed"
    assert not receipt_gap(ASK, CLAIM, [_receipt("current_time", effect="read_only", **{**args, "basis": "service_host"}),
                                       _receipt(item=ITEM)])


def test_send_receipt_does_not_prove_a_different_literal_payload():
    args = dict(recipient="Bob", channel_id="room", delivery_id="one", text="ready")
    receipt = _receipt("send_message", args=args, recipient="Bob", receipt={
        "channel_id": "room", "delivery_id": "one", "external_message_id": "remote",
        "magi_session_id": "s", "delivered_at_ms": 100,
    })
    assert not receipt_gap('Send Bob a message "ready"', "Sent.", [receipt])
    assert receipt_gap('Send Bob a message "waiting"', "Sent.", [receipt])


def test_quoted_mutation_must_bind_the_destination_and_the_written_text(tmp_path):
    path = str(tmp_path.resolve() / "report.md")
    receipt = _receipt("file_write", args=dict(path=path, content="Hello"), effect="local_write", path=path,
                       workspace=str(tmp_path.resolve()), readback_verified=True, mode="overwrite",
                       validation_targets=[{"path": path, "content_sha256": hashlib.sha256(b"Hello").hexdigest()}])
    assert not receipt_gap("请将“Hello”保存到 report.md。", "已保存。", [receipt])
    assert receipt_gap("请将“Bye”保存到 report.md。", "已保存。", [receipt])


@pytest.mark.parametrize("uncertain", [True, False])
def test_effect_without_a_trusted_outcome_cannot_echo_a_success_claim(uncertain):
    from magi.agent.execution.function_calling.responses import blocked_outcome_message

    evidence = [ToolExecutionEvidence(
        "mcp__demo__submit", True, "unknown", "unknown",
        error_code="TOOL_EFFECT_UNCERTAIN" if uncertain else None,
    )]
    decision = CompletionGate().evaluate(policy=CompletionPolicy(), evidence=evidence, repair_iterations=0)
    coverage = action_coverage(RunInstructions("Submit the report"), evidence)
    text = blocked_outcome_message(decision.reason_code, coverage=coverage, user_input="Submit the report", evidence=evidence)
    assert "All done" not in text and "retrying" in text


def test_corrected_time_preserves_the_requested_day_and_independent_action():
    text = "帮我设置明天北京时间早上九点的提醒。\n改到上午十点。\n再发条消息给小王。"
    assert receipt_gap(text, "已设置。", [_receipt(item=ITEM)]) == "partial"
    assert not receipt_gap(text, "已设置并发出了。", [_receipt(item=ITEM), _send("小王")])
    assert receipt_gap(text, "已设置。", [_receipt(item={**ITEM, "remind_at": "2031-01-02T10:00:00+08:00"})])


@pytest.mark.asyncio
async def test_full_file_claim_requires_every_displayed_range_from_one_revision(tmp_path):
    from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
    from magi.agent.execution.function_calling.types import ToolCallResult
    from magi.tools.builtin.file_read_tool import FileReadTool
    from magi_plugin_sdk.capability_tools import CapabilityContext

    path = tmp_path / "A.txt"
    path.write_bytes(("🙂\r\n" * 380).encode())
    context = CapabilityContext(agent_id="chat", workspace=str(tmp_path))
    question = "请读取整个文件 A.txt 的全文"
    formatter = FunctionCallingPostprocessor(max_payload_chars=512)

    async def read(offset):
        args = {"path": str(path), "offset": offset}
        result = await FileReadTool().execute(args, context)
        assert result.success and result.data["is_complete"]
        actions = bind_actions(
            "file_read", args, success=True, result=result.data, user_id="owner", session_id="s", workspace=str(tmp_path),
        )
        call = ToolCallResult(f"call-{offset}", "file_read", True, data=result.data, action_receipts=actions)
        projection = formatter.project_tool_result("file_read", call, evidence_ref="body")
        item = ToolExecutionEvidence(
            tool_name="file_read", success=True, effect_class="read_only", replay_policy="read_only",
            action_receipts=projection.receipts, tool_call_id=call.tool_call_id,
        )
        return ToolExecutionEvidence.from_dict(item.to_dict())

    first = await read(0)
    assert action_coverage(RunInstructions(question), [first]).missing
    pages = [first]
    while not pages[-1].action_receipts[0].complete:
        assert len(pages) < 20
        pages.append(await read(pages[-1].action_receipts[0].range_end))
    assert len(pages) >= 3
    assert action_coverage(RunInstructions(question), pages[-1:]).missing
    assert action_coverage(RunInstructions(question), [pages[0], *pages[2:]]).missing
    assert action_coverage(RunInstructions(question), pages, refs=(pages[-1].tool_call_id,)).missing
    assert action_coverage(RunInstructions(question), pages, refs=tuple(page.evidence_id for page in pages)).verified
    assert action_coverage(RunInstructions(question), list(reversed(pages))).verified
    path.write_bytes(b"y" * path.stat().st_size)
    assert action_coverage(RunInstructions(question), [*pages[:-1], await read(pages[-1].action_receipts[0].offset)]).missing


def test_extraction_limit_cannot_count_as_a_full_attachment_read():

    receipt = _receipt(
        "read_chat_attachment", effect="read_only", args={"attachment_id": "a"},
        attachment={"attachment_id": "a", "original_name": "A.txt"}, content_kind="text",
        version="rev", offset=0, total_chars=2, text="你好", source_truncated=True, is_complete=True,
    )
    assert action_coverage(RunInstructions("请读取整个文件 A.txt 的全文"), [receipt]).missing

@pytest.mark.parametrize("uncertain", [False, True])
def test_exhausted_budget_reports_only_verified_goals_and_pending_actions(uncertain):
    from dataclasses import replace
    from magi.agent.execution.function_calling.responses import exhausted_task_outcome
    from magi.tools.effect_ledger import ToolEffectState

    query = "帮我设个2031年1月1日北京时间上午十点给外婆打电话的提醒。再帮我发条消息给小王。"
    records = [replace(_receipt(item=ITEM, private="private diagnostic"), effect_state=ToolEffectState.SUCCEEDED)]
    if uncertain:
        records.append(replace(_receipt("send_message", ok=False), effect_state=ToolEffectState.UNCERTAIN))
    coverage = action_coverage(RunInstructions(query), records)
    outcome = exhausted_task_outcome(user_input=query, coverage=coverage, evidence=records, iteration=3, failures=[])
    assert outcome.effects.applied == 1
    assert outcome.effects.uncertain == int(uncertain)
    assert outcome.delivery_status == ("uncertain" if uncertain else "partial")
    assert not outcome.succeeded and "额度已用完" in outcome.content
    assert "已核实" in outcome.content and "还没核实 发送消息 小王" in outcome.content
    assert "private" not in outcome.content
    assert ("避免重复操作" in outcome.content) == uncertain


@pytest.mark.parametrize("reason", ["required_plan_incomplete", "todo_evidence_missing", "plan_cancelled", "plan_blocked"])
def test_rejected_proposal_only_preserves_confirmed_targets(reason: str) -> None:
    from magi.agent.execution.function_calling.responses import blocked_outcome_message

    question = "帮我设个2031年1月1日北京时间上午十点给外婆打电话的提醒。"
    evidence = [_receipt(item=ITEM)]
    coverage = action_coverage(RunInstructions(question), evidence)
    text = blocked_outcome_message(reason, coverage=coverage, user_input=question, evidence=evidence)

    assert "任务全部完成" not in text
    assert "已核实 设置提醒" in text
    assert "必做步骤" in text

@pytest.mark.parametrize("query", [
    "读 west.txt 和 east.txt，只返回代码。",
    "请读 west.txt 和 east.txt",
    "帮我读一下 west.txt 和 east.txt",
    "先读取文件 west.txt 和 east.txt。",
    "Read west.txt and east.txt.",
    "Inspect the files west.txt and east.txt.",
])
def test_direct_file_requests_require_every_named_target(query):
    assert [goal.target for goal in requested_actions(query)] == ["west.txt", "east.txt"]
    assert RunInstructions(query).hold_answer
    assert receipt_gap(query, "A/B", []) == "file"
    assert receipt_gap(query, "A/B", [_read("/work/east.txt")]) == "partial"
    assert not receipt_gap(query, "A/B", [_read("/work/east.txt"), _read("/work/west.txt")])


@pytest.mark.parametrize("query", [
    '请读 "release notes.markdownx"。',
    'Read "release notes.markdownx".',
])
def test_file_request_and_target_parser_agree_on_quoted_names(query):
    assert [goal.target for goal in requested_actions(query)] == ["release notes.markdownx"]
    assert receipt_gap(query, "First", [_read("/work/notes.markdownx")]) == "file"
    assert not receipt_gap(query, "First", [_read("/work/release notes.markdownx")])


@pytest.mark.parametrize("query", [
    "请保存文件。", "保存到桌面。", "请将附件保存到桌面。", "Save the file.",
])
def test_unnamed_file_destination_still_requires_a_write(query):
    assert [(g.kind, g.target) for g in requested_actions(query)] == [("save", "")]
    assert RunInstructions(query).hold_answer
    assert receipt_gap(query, "Done.", []) == "unconfirmed"


@pytest.mark.parametrize(("query", "reply"), [
    ("保存附件作为贴纸", "贴纸已加入收藏。"),
    ("Save attachment as sticker.", "Added it to your sticker library."),
])
def test_sticker_attachment_is_not_a_file_destination(query, reply):
    saved = _receipt(
        "chat_stickers", effect="local_write",
        args={"action": "save", "attachment_id": "a", "name": "happy"},
        sticker={"sticker_id": "st_0123456789abcdef01234567", "name": "happy"},
    )
    assert requested_actions(query) == ()
    assert receipt_gap(query, reply, [saved]) is None


@pytest.mark.parametrize("sentence", [
    "我读 west.txt 时发现少了内容",
    "不要读 west.txt",
    "请别读 west.txt",
    "请不要读取 west.txt",
    "请翻译‘读 west.txt’",
    "他写了“读取 west.txt”这句话。",
    "Is “read west.txt” grammatical?",
    "Read this sentence aloud.",
    "Please do not read west.txt.",
    "Please don’t read west.txt.",
    "Read user@example.com aloud.",
    "读 https://example.org",
    "请读这首诗",
    "阅读建议见 west.txt",
    "今天读书，明天再讨论 west.txt",
])
def test_references_to_reading_do_not_create_file_obligations(sentence):
    assert not requested_actions(sentence)
    assert not receipt_gap(sentence, "OK", [])

@pytest.mark.parametrize("query", [
    "读取 west.txt。只给答案，不要保存任何文件。",
    "读 west.txt，不要读取 east.txt。",
    "读 west.txt，但不要保存到 east.txt。",
    "Read west.txt, please don't save it as east.txt.",
    "Read west.txt and do not open east.txt.",
    'Read "west.txt" and do not open east.txt.',
    'Read "west.txt", and do not save to "east.txt".',
    "Do not read east.txt, then read west.txt.",
    "Read west.txt, and don't save anything.",
    "Read west.txt and don't send an email.",
])
def test_negated_followup_does_not_require_the_forbidden_action(query):
    assert [(item.kind, item.target) for item in requested_actions(query)] == [("file", "west.txt")]
    assert receipt_gap(query, "ALPHA", []) == "file"
    assert not receipt_gap(query, "ALPHA", [_read("/work/west.txt")])


@pytest.mark.parametrize("target,actual,match", [
    ("west.txt", "other/west.txt", False),
    ("sheets/west.txt", "stale/sheets/west.txt", False),
    ("sheets/west.txt", "sheets/west.txt", True),
    ("./sheets/../west.txt", "west.txt", True),
])
@pytest.mark.parametrize("verb", ["Read", "Save to"])
def test_file_receipts_bind_paths_to_the_execution_workspace(target, actual, match, verb):
    path = os.path.normpath("/work/" + actual)
    if verb == "Read":
        item = _read(path)
    else:
        item = _receipt(
            "file_write", args={"path": actual, "content": "ALPHA"},
            path=path, mode="overwrite", readback_verified=True,
            validation_targets=[{
                "path": os.path.realpath(path), "content_sha256": hashlib.sha256(b"ALPHA").hexdigest(),
            }],
        )
    assert item.action_receipts[0].confirmed
    query = f"{verb} {target}"
    assert (receipt_gap(query, "Done.", [item]) is None) is match
    assert (receipt_gap(query, "Done.", [ToolExecutionEvidence.from_dict(item.to_dict())]) is None) is match


def test_reply_can_name_an_explicitly_selected_file_without_repeating_its_directory():
    proof = _read("/work/sheets/west.txt")
    assert not receipt_gap("Read sheets/west.txt", "Read west.txt.", [proof])
    assert receipt_gap("Read sheets/west.txt", "Read others/west.txt.", [proof])


def _delivery(body, key, *, remote=None, ok=True):
    return _receipt(
        "send_message", ok=ok, recipient="小王",
        args={"recipient": "小王", "channel_id": "c", "delivery_id": key, "text": body},
        receipt=dict(channel_id="c", magi_session_id="s", delivery_id=key, delivered_at_ms=1,
                     external_message_id=remote or f"remote-{key}"),
    )


@pytest.mark.parametrize("reply", ["两条消息都发给小王了。", "已发送2条消息。"])
def test_one_delivery_cannot_support_a_larger_count_in_the_reply(reply):
    evidence = [_delivery("甲", "first")]
    assert not receipt_gap("发给小王“甲”。", "已发送。", evidence)
    assert receipt_gap("发给小王“甲”。", reply, evidence) == "partial"


def test_distinct_deliveries_are_events_and_each_goal_has_its_own_proof():

    first, second = _delivery("甲", "first"), _delivery("乙", "second")
    question = "发给小王“甲”。再发给小王“乙”。"
    evidence = [ToolExecutionEvidence.from_dict(e.to_dict()) for e in (second, first)]
    assert not receipt_gap(question, "两条消息都发给小王了。", evidence)
    coverage = action_coverage(RunInstructions(question), evidence)
    assert [r.evidence_id for r in coverage.checks] == [first.evidence_id, second.evidence_id]
    assert action_coverage(RunInstructions(question), evidence, refs=(first.evidence_id,)).missing
    for other in (
        first, _delivery("乙", "first"), _delivery("乙", "second", remote="remote-first"),
        _delivery("乙", "second", ok=False),
    ):
        partial = action_coverage(RunInstructions(question), [first, other])
        assert len(partial.missing) == len(partial.verified) == 1
        text = partial.partial_message(question)
        assert "(#1)" in text and "(#2)" in text and "甲" not in text and "乙" not in text


def test_general_message_and_specific_message_cannot_compete_for_the_same_receipt():

    first, second = _delivery("甲", "one"), _delivery("乙", "two")
    question = "给小王发条消息。再发给小王“甲”。"
    assert not action_coverage(RunInstructions(question), [first, second]).missing
    assert action_coverage(RunInstructions(question), [first]).missing


@pytest.mark.parametrize(("question", "claim", "accepted"), [
    ("明天上午十点提醒我给外婆打电话。", "设好了，明天上午十点给外婆打电话。", True),
    ("明天上午十点提醒我“去医院”。", "已设置明天上午十点去医院的提醒。", False),
    ("设置一个明天上午十点“去医院”的提醒。", "已安排。", False),
    ("明天上午十点提醒我给外婆打电话。", "已设置明天上午十点“去医院”的提醒。", False),
    ("明天上午十点提醒我给外婆打电话。", "周五上午十点提醒你给外婆打电话。", False),
    ("周三上午十点提醒我给外婆打电话。", "提醒已经安排好了。", True),
    ("本周三上午十点提醒我给外婆打电话。", "设好了。", True),
    ("下周三上午十点提醒我给外婆打电话。", "设好了。", False),
    ("周五上午十点提醒我给外婆打电话。", "已设好周五上午十点的提醒。", False),
    ("星期三日本时间上午十点提醒我给外婆打电话。", "已设置。", False),
    ("一会提醒我给外婆打电话。", "提醒已经安排好了。", False),
    ("今天下午提醒我给外婆打电话。", "设好了。", False),
    ("明天提醒我给外婆打电话。", "已安排，后天上午十点。", False),
])
def test_calendar_and_literal_title_are_independent_in_both_directions(question, claim, accepted):
    assert RunInstructions(question).hold_answer
    assert (receipt_gap(question, claim, [_receipt(item=ITEM)]) is None) is accepted


def test_english_subject_weekday_and_zone_round_trip():
    proof = _receipt(item={**ITEM, "title": "call my aunt"})
    assert not receipt_gap("Remind me to call my aunt on Wednesday at 10 AM.", "Done.", [proof])
    for subject in ["call my aunt on Friday at 10 AM", '“call my uncle” on Wednesday at 10 AM',
                    "call my aunt on Wednesday at 10 AM UTC"]:
        assert receipt_gap(f"Remind me to {subject}.", "Done.", [proof])


@pytest.mark.parametrize(("question", "reply"), [
    ("五分钟后提醒我喝水。", "我没能设好。到时我会提醒你。"),
    ("不要提醒我喝水。", "我会提醒你喝水。"),
    ("读一下 A.txt。", "读好了，也给小王发了消息。"),
    ("读一下 A.txt。不要发给小王。", "读完了，已发给小王。"),
    ("读一下 A.txt。", "读了A.txt并已发送给小王。"),
    ("读一下 A.txt。", "读完了，消息已发给小王。"),
    ("Read A.txt.", "I read A.txt and sent it to Bob."),
    ("读一下 A.txt。", "读完了。提醒已经安排好了。"),
    ("读一下 A.txt。", "读完了。已保存到 B.txt。"),
    ("请不要发给小王。", "消息已发给小王。"),
    ("给我发条消息。", "我没办法访问通讯录，不过消息已发出。"),
    ("一会提醒我喝水。", "提醒已经安排好了。"),
])
@pytest.mark.asyncio
async def test_unproved_extra_claim_cannot_reach_the_terminal_answer(question, reply):
    from magi.agent.execution.function_calling.run_journal import FunctionCallingRunJournal

    run = AgentRunRequest(turn=UserTurnInput(text=question), selected_tools=[], user_id="owner",
                          system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(messages=[], effective_system_prompt="system", tools=[],
                                     tool_evidence=[_read("/work/A.txt")] if "A.txt" in question else [],
                                     instructions=RunInstructions(question), iteration=1)
    assert state.hold_answer
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=reply),
        run_input=run,
    )
    terminal = await FunctionCallingRunJournal(object()).record_terminal(state, outcome)
    assert not terminal.succeeded and terminal.delivery_status != "completed"
    assert reply not in terminal.content and "小王" not in terminal.content


@pytest.mark.parametrize("original,withdrawal", [
    ("读一下 A.txt。", "不用读了，直接回复收到。"),
    ("明天上午十点提醒我给外婆打电话。", "不用提醒了，直接回复收到。"),
])
def test_withdrawal_drops_one_domain_but_does_not_validate_a_claim(original, withdrawal):
    text = f"{original}\n{withdrawal}"
    assert not receipt_gap(text, "收到。", [])
    assert not requested_actions(text)
    assert receipt_gap(text, "消息已经发送。", [])
    assert receipt_gap(f"读一下 B.txt。{original}\n{withdrawal}", "收到。", []) == (
        "file" if "提醒" in original else None
    )


def test_dispatch_scope_survives_checkpoint_and_cannot_be_lent_to_a_revision():
    from dataclasses import replace

    before = "读一下 A.txt。"
    goal, = requested_actions(before)
    earlier = replace(_read("/work/B.txt"), instruction_version=3, action_goal_ids=(goal.fingerprint(),))
    restored = ToolExecutionEvidence.from_dict(earlier.to_dict())
    assert restored.instruction_version == 3
    assert receipt_gap(before + "\n改为读一下 B.txt。", "读完了。", [restored])
    kept = replace(_read("/work/A.txt"), action_goal_ids=(goal.fingerprint(),))
    assert not receipt_gap(before + "\n只输出一行。", "读完了。", [kept])
    assert receipt_gap(before + "\n改为读一下 A.txt。", "读完了。", [kept])
    assert not receipt_gap("读一下 B.txt。", "读完了。", [_read("/work/B.txt")])


@pytest.mark.parametrize("query", [
    "发给小王“甲”，发给小王“乙”。",
    "发给小王“甲”再发给小王“乙”。",
    "分别发给小王“甲”和“乙”。",
    "分别把“甲”、“乙”发给小王。",
    'Send 小王 a message "甲" and send 小王 a message "乙".',
])
def test_distinct_deliveries_survive_clause_joining(query):

    targets = requested_actions(query)
    assert [g.target for g in targets] == ["小王", "小王"]
    assert [g.content_digest for g in targets] == [hashlib.sha256(value.encode()).hexdigest() for value in "甲乙"]
    first, second = _delivery("甲", "one"), _delivery("乙", "two")
    assert receipt_gap(query, "小王收到了。", [first]) == "partial"
    assert not receipt_gap(query, "两条消息都发给小王了。", [second, first])
    assert not action_coverage(RunInstructions(query), [first, second]).missing


def test_message_body_cannot_add_a_destination_request_or_withdrawal():
    body = "发给小王，别发给小李。再发给张三。contact@example.com"
    goals = requested_actions(f"发给小王“{body}”。")
    assert len(goals) == 1 and goals[0].target == "小王"
    assert goals[0].content_digest == hashlib.sha256(body.encode()).hexdigest()


@pytest.mark.parametrize(("request_text", "target"), [
    ("发给小王“甲”。发给小李“乙”。\n不要发给小王。", "小李"),
    ("先发给小李“甲”，再发给小王“乙”，不要发给小李。", "小王"),
    ("Send Bob a message. Send Ana a message.\nDo not send to Bob.", "Ana"),
    ("读取 a.txt 和 b.txt。\n不要再读 a.txt。", "b.txt"),
    ('Read "a.txt" and "b.txt".\nDo not read "a.txt".', "b.txt"),
])
def test_named_withdrawal_only_releases_its_own_obligation(request_text, target):
    assert [item.target for item in requested_actions(request_text)] == [target]


@pytest.mark.parametrize("replacement", ["改成“去医院”。", "改成提醒我“去医院”。", "改为「去医院」。"])
def test_subject_correction_keeps_the_time_and_replaces_the_subject(replacement):
    text = "明天上午十点提醒我给外婆打电话。\n" + replacement
    goal, = requested_actions(text)
    assert goal.literal_title == "去医院"
    assert receipt_gap(text, "设好了。", [_receipt(item=ITEM)])
    assert not receipt_gap(text, "设好了。", [_receipt(item={**ITEM, "title": "去医院"})])
    assert receipt_gap(text, "设好了。", [
        _receipt(item={**ITEM, "title": "去医院", "remind_at": "2031-01-02T10:00:00+08:00"}),
    ])


def test_correction_of_one_reminder_preserves_independent_objectives():
    text = "周三上午十点提醒我“喝水”，周三下午两点提醒我“吃药”。\n改到下午三点。"
    first, second = requested_actions(text)
    assert first.literal_title == "喝水" and first.calendar.clocks == ((10, 0, None),)
    assert second.literal_title == "吃药" and second.calendar.clocks == ((15, 0, None),)
    assert first.calendar.weekdays == second.calendar.weekdays == ((2, None),)


@pytest.mark.parametrize("reply", [
    "设好了，明天十点提醒你“去医院”。",
    "已经设好了。周五十点给外婆打电话。",
    "已经设好了。周五。",
    "已设置。\n- 时间：明天十一点\n- 事项：去医院",
    "提醒已设好。\n**事项**：去医院\n**时间**：明天十点",
    "提醒已安排。\n明天早上 10:00。\n事项：去医院。",
    "设好了。时间：2031-01-01 11:00。",
    "设好了。时间：2031-01-02 10:00。",
    "设好了。时间：2031年1月2日 10:00。",
    "设好了。时间：2031-01-01T10:00:00+07:00。",
    "设好了。时间：2031-01-01T10:00:00Z。",
    "提醒已经安排好了。时间：明天上午十点。内容：给外公打电话。",
])
def test_single_reminder_details_must_describe_the_confirmed_state(reply):
    evidence = [_receipt(item=ITEM)]
    assert receipt_gap(ASK, reply, evidence) == "partial"


@pytest.mark.parametrize("reply", [
    "设好了，明天十点给外婆打电话。",
    "已经设好了。周三十点给外婆打电话。",
    "已设置。\n- 时间：明天十点\n- 事项：给外婆打电话",
    "提醒已设好。\n**事项**：给外婆打电话\n**时间**：明天十点",
    "提醒已安排。\n明天早上 10:00，给外婆打电话。",
    "设好了。时间：2031-01-01 10:00。",
    "设好了。时间：2031-01-01T10:00:00+08:00。",
    "设好了。时间：2031年1月1日 10:00 GMT+8。",
    "提醒已经安排好了。时间：明天上午十点。内容：给外婆打电话。",
    "设好了。明天十一点还要再提醒你吗？",
    "提醒已设好。每天喝水很重要，尤其是下午2点。",
    "提醒已经安排好了。后天的会议也祝你顺利。",
])
def test_single_reminder_can_repeat_matching_details(reply):
    assert not receipt_gap(ASK, reply, [_receipt(item=ITEM)])


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["提醒没设成功。先用手机定个 5 分钟计时器吧。", "提醒已设好。"])
async def test_clock_and_failed_write_do_not_deliver_any_part_of_a_reminder(reply):
    from magi.agent.execution.function_calling.run_journal import FunctionCallingRunJournal
    from magi.core.chat_read_models import assistant_delivery_state

    query = "过5分钟提醒我喝水"
    request = AgentRunRequest(turn=UserTurnInput(text=query), selected_tools=[], user_id="owner",
                              system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(
        messages=[], effective_system_prompt="system", tools=[], instructions=RunInstructions(query),
        tool_evidence=[_receipt("current_time", effect="read_only"), _receipt("schedule", ok=False)],
    )
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=reply),
        run_input=request,
    )
    terminal = await FunctionCallingRunJournal(object()).record_terminal(state, outcome)
    assert terminal.delivery_status == "none"
    assert assistant_delivery_state(terminal.status, terminal.delivery_status, terminal.failure_reason) == "blocked"
    assert not terminal.succeeded
    assert (terminal.content == reply) == ("没设成功" in reply)


@pytest.mark.parametrize(("query", "reply", "expected", "proof"), [
    (ASK, "已设置明天十一点去医院的提醒。", "设置提醒", _receipt(item=ITEM)),
    ("发给小王“甲”。", "已发给小李。", "发送消息 小王", _delivery("甲", "first")),
    ("发给小王“甲”。", "发送失败了，请自己再发一次。", "发送消息 小王", _delivery("甲", "first")),
    ("发给小王“甲”。", "还没发出去。", "发送消息 小王", _delivery("甲", "first")),
    ("读取 A.txt。", "已读完 B.txt。", "读文件 A.txt", _read("/work/A.txt")),
])
@pytest.mark.asyncio
async def test_unsupported_answer_does_not_erase_verified_actions(query, reply, expected, proof):
    from magi.agent.execution.function_calling.run_journal import FunctionCallingRunJournal

    request = AgentRunRequest(turn=UserTurnInput(text=query), selected_tools=[], user_id="owner",
                              system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT)
    state = FunctionCallingStepState(messages=[], effective_system_prompt="system", tools=[],
                                     tool_evidence=[proof], instructions=RunInstructions(query), iteration=1)
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=reply),
        run_input=request,
    )
    terminal = await FunctionCallingRunJournal(object()).record_terminal(state, outcome)
    assert not terminal.succeeded and terminal.delivery_status == "partial"
    assert f"已核实 {expected}" in terminal.content
    assert reply not in terminal.content
    assert not any(text in terminal.content for text in ("医院", "小李", "B.txt", "没拿到", "再发一次", "甲"))


@pytest.mark.parametrize("sentence", [
    "I set a reminder to go to school on Wednesday at 10 AM.",
    "I will remind you to go to school at 10 AM on Wednesday.",
    "Scheduled.\nTime: Wednesday, 10 AM\nSubject: go to school",
])
def test_english_calendar_details_preserve_prepositions_in_the_subject(sentence):
    query = "Remind me to go to school at 10 AM on Wednesday."
    proof = _receipt(item={**ITEM, "title": "go to school"})
    assert not receipt_gap(query, sentence, [proof])
    assert receipt_gap(query, sentence.replace("go to school", "“go to work”"), [proof])
    assert receipt_gap(query, sentence.replace("10 AM", "11 AM"), [proof])


@pytest.mark.parametrize("text", [
    "我上次把文件发给谁了？",
    "查我的记录，昨天发给小王的附件，列成表格。",
    "查我的记录，昨天提醒我带伞的是谁？",
    "我以前为什么取消了任务？",
    "我上次读取文件 A.txt 的时间是什么时候？",
    "What file did I save to A.txt yesterday?",
    "When did I open the file A.txt?",
    "Hi, when did I open report.txt?",
    "Just checking, what did I save in out.txt?",
])
def test_historical_predicates_never_create_new_obligations(text):
    assert not requested_actions(text)
    assert not receipt_gap(text, "昨天。", [])
    assert receipt_gap(text, "消息已发送。", [])


@pytest.mark.parametrize(("text", "kind", "target"), [
    ("我上次把文件发给谁了？再给小李发条消息。", "send", "小李"),
    ("不管昨天发生了什么都请发给小李。", "send", "小李"),
    ("不要把昨天做了什么发给小李。", "deny", "小李"),
    ("查我的记录，昨天发给小王的附件，再发给小李。", "send", "小李"),
    ("把昨天发给小王的附件发给小李。", "send", "小李"),
    ("请不要把昨天发给小王的附件发给小李。", "deny", "小李"),
    ("把我上次的回复发给小王。", "send", "小王"),
    ("读取我昨天保存的 A.txt。", "file", "A.txt"),
    ("When did I open A.txt? Read B.txt.", "file", "B.txt"),
    ("能把我之前的附件发给小李吗？", "send", "小李"),
])
def test_event_reference_cannot_take_over_a_separate_instruction(text, kind, target):
    from magi.control.actions.requirements import action_requirements

    constraints = action_requirements(text)
    if kind == "deny":
        assert not constraints.required
        assert [(g.kind, g.target) for g in constraints.forbidden] == [("send", target)]
    else:
        assert [(g.kind, g.target) for g in constraints.required] == [(kind, target)]
        assert receipt_gap(text, "Done.", [])


@pytest.mark.parametrize("pair", ["“”", "‘’", "「」", "『』", '""', "''", "\x60\x60"])
def test_literal_boundaries_agree_for_action_targets_payloads_and_claims(pair):
    start, end = pair
    body = "提醒我开会，别发给小李。\n再发给张三。contact@example.com"
    literal = start + body + end
    query = f"发给小王{literal}。"
    assert [(g.kind, g.target, g.content_digest) for g in requested_actions(query)] == [
        ("send", "小王", hashlib.sha256(body.encode()).hexdigest()),
    ]
    assert receipt_gap(query, "已发给小王。", [_delivery("wrong", "one")])
    assert not receipt_gap(query, "已发给小王。", [_delivery(body, "one")])
    assert not receipt_gap("请列举成功的例子。", f"例子有{start}好的。消息已发送。{end}", [])
    assert receipt_gap("请列举成功的例子。", f"例子有{literal}。消息已发送。", [])
    path = "release notes.md"
    assert [g.target for g in requested_actions(f"读{start}{path}{end}。")] == [path]


@pytest.mark.parametrize("pair", ["“”", "‘’", "「」", "『』", '""', "''", "\x60\x60"])
def test_quoted_command_as_operand_does_not_suppress_the_outer_request(pair):
    literal = pair[0] + "请发给小李" + pair[1]
    assert not requested_actions(literal)
    assert [(g.kind, g.target) for g in requested_actions(f"{literal}发给小王。")] == [("send", "小王")]


def test_apostrophes_are_not_opening_quotes():
    assert [g.target for g in requested_actions("Read John's report.txt. Send Ana a message.")] == ["report.txt", "Ana"]


@pytest.mark.parametrize(("text", "reads", "output"), [
    ("查一下记录，把我之前的原值保存到 reference.txt。", [], "reference.txt"),
    ("查看我的记忆并写入 reference.txt。", [], "reference.txt"),
    ("查看我的记忆，写入“reference.txt”。", [], "reference.txt"),
    ("Read my notes and save a table to reference.txt.", [], "reference.txt"),
    ("Open my records and save it as ‘reference.txt’.", [], "reference.txt"),
    ("Read my original and write it to the file `dest.txt`.", [], "dest.txt"),
    ("读取 a.txt 后保存到 b.txt。", ["a.txt"], "b.txt"),
    ("读取文件并将摘要保存到 b.txt。", [""], "b.txt"),
    ("读取附件并另存为“复件.txt”。", [""], "复件.txt"),
    ("Read the attached file and save the summary to report.md.", [""], "report.md"),
    ("读取并编辑 same.txt。", ["same.txt"], "same.txt"),
    ('Read and edit "same.txt".', ["same.txt"], "same.txt"),
    ("读取“input.txt”后保存到“output.txt”。", ["input.txt"], "output.txt"),
    ("读取 A.txt 和 B.txt 后另存到 C.txt。", ["A.txt", "B.txt"], "C.txt"),
])
def test_only_a_shared_object_may_bind_both_read_and_write(text, reads, output):
    goals = requested_actions(text)
    assert [(g.kind, g.target) for g in goals] == [*(("file", path) for path in reads), ("save", output)]
    assert not goals[-1].content_digest


@pytest.mark.parametrize("text", [
    "不要读文件，也不用提醒我喝水。",
    "请不要打开文件，并别再提醒了。",
    "Do not read the file, and no need to remind me.",
])
def test_independent_prohibitions_remove_both_obligations(text):
    actions = RunInstructions("打开文件。过5分钟提醒我喝水。").append(text).actions
    assert not actions.required
    assert [goal.kind for goal in actions.forbidden] == ["file", "reminder"]


@pytest.mark.parametrize("text", [
    "不要读取 a.txt 并保存到 b.txt。",
    'Do not open "a.txt" and write it to "b.txt".',
])
def test_withdrawal_binds_each_file_to_its_own_operation(text):
    from magi.control.actions.requirements import action_requirements

    constraints = action_requirements(text)
    assert not constraints.required
    assert [(g.kind, g.target) for g in constraints.forbidden] == [("file", "a.txt"), ("save", "b.txt")]


@pytest.mark.parametrize(("text", "expected"), [
    ("Read save.txt.", [("file", "save.txt")]),
    ("Read files A.txt and save.txt.", [("file", "A.txt"), ("file", "save.txt")]),
    ("Please save read.md.", [("save", "read.md")]),
    ('Read and edit "read.txt" and "write.txt".',
     [("file", "read.txt"), ("file", "write.txt"), ("save", "read.txt"), ("save", "write.txt")]),
])
def test_file_names_are_neither_commands_nor_write_contents(text, expected):
    goals = requested_actions(text)
    assert [(g.kind, g.target) for g in goals] == expected
    assert not any(g.content_digest for g in goals)


def _saved(filename):
    path = f"/work/{filename}"
    return _receipt(
        "file_write", args={"path": filename, "content": "ALPHA"}, effect="local_write",
        path=path, mode="overwrite", readback_verified=True,
        validation_targets=[{"path": os.path.realpath(path), "content_sha256": hashlib.sha256(b"ALPHA").hexdigest()}],
    )


@pytest.mark.parametrize("reply", [
    "I read A.txt and saved it to B.txt.",
    'I opened "A.txt" and saved it to "B.txt".',
    "已读取 A.txt 并保存到 B.txt。",
    "已读取“A.txt”并保存到“B.txt”。",
    "我已读取 A.txt，并已将内容保存到 B.txt。",
    "Saved B.txt after reading A.txt.",
])
def test_combined_confirmation_checks_each_reported_file_independently(reply):
    question = "Read A.txt and save it to B.txt."
    proof = [_read("/work/A.txt"), _saved("B.txt")]
    assert not receipt_gap(question, reply, proof)
    for name in ("A.txt", "B.txt"):
        assert receipt_gap(question, reply.replace(name, "imaginary.txt"), proof) == "partial"


@pytest.mark.parametrize(("question", "reply"), [
    ("Save to B.txt.", "I read B.txt and saved it to B.txt."),
    ("Save to B.txt.", "已读取 B.txt 并保存到 B.txt。"),
    ("Save to B.txt.", "Saved B.txt after reading B.txt."),
    ("Save to B.txt.", "我已查看 B.txt。已保存到 B.txt。"),
    ("Read B.txt.", "I read B.txt and saved it to B.txt."),
    ("Read B.txt.", "已读取 B.txt 并保存到 B.txt。"),
    ("Read B.txt.", "已读取 B.txt 并发给小王了。"),
])
def test_matching_name_cannot_hide_an_unproved_second_action(question, reply):
    proof = _read("/work/B.txt") if question.startswith("Read") else _saved("B.txt")
    assert receipt_gap(question, reply, [proof]) == "partial"


@pytest.mark.parametrize("reply", [
    "I checked my notes and saved a table to B.txt.",
    "已查看我的记录并保存到 B.txt。",
])
def test_checking_a_record_does_not_claim_a_read_of_the_destination(reply):
    assert not receipt_gap("Read my notes and save a table to B.txt.", reply, [_saved("B.txt")])


@pytest.mark.parametrize("path", [
    "notes.txt-other",
    "notes.txt_draft",
    "a.txt.tmpFileNamedLong",
    "a" * 258 + ".txt",
    "folder/" * 80 + "save.txt",
    r"C:\reports\read.md",
    "/work/files/archive.tar.gz",
])
def test_file_target_preserves_the_whole_unquoted_token(path):
    for text, kind in [(f"Save {path}.", "save"), (f"读取 {path}。", "file")]:
        assert [(g.kind, g.target) for g in requested_actions(text)] == [(kind, path)]


def test_quoted_long_filename_is_one_object_even_when_it_includes_verbs():
    path = "files/" * 76 + "read and save.final_draft"
    goals = requested_actions(f'Save "{path}".')
    assert [(g.kind, g.target) for g in goals] == [("save", path)]
    assert not goals[0].content_digest


@pytest.mark.parametrize("obj", ["notes.md/", "notes.md/child", "3.14", "2025.01.01"])
def test_non_file_operand_never_turns_into_a_file_prefix(obj):
    assert not requested_actions(f"Read {obj}")


def test_a_truncated_filename_is_a_conflict_before_approval(tmp_path):
    from magi.agent.execution.action_proposal import consistent_with_request

    def can_propose(path: str) -> bool:
        return consistent_with_request(
            "file_write", {"path": path, "content": "sample"},
            instructions=RunInstructions("Save notes.txt-other."), evidence=[], workspace=str(tmp_path),
        )

    assert not can_propose("notes.txt")
    assert can_propose("notes.txt-other")


def test_only_the_clock_available_at_registration_governs_a_relative_reminder():
    def clock(t):
        return _receipt("current_time", effect="read_only", basis="interaction_client",
                        local_datetime=f"2030-12-31T{t}+08:00", timezone="Asia/Shanghai")

    proof = _receipt(item={**ITEM, "title": "补充水分", "remind_at": "2030-12-31T11:27:00+08:00"})
    rows = [clock("11:22:00"), proof, clock("11:24:00")]
    question = "过5分钟提醒我喝水"
    assert not receipt_gap(question, "设好了。五分钟后提醒你喝点水。提醒已经安排好了。", rows)
    assert receipt_gap(question, "提醒已设置。时间：11:35。", rows) == "partial"
    assert receipt_gap(question, "设好了。", [rows[-1], proof])
    assert receipt_gap(question, "设好了。", [proof, rows[0]])
    assert receipt_gap(question, "设好了。", [])


def test_new_free_form_instruction_cannot_reuse_an_old_objective_with_the_same_clock():
    from dataclasses import replace

    query = "明天十点提醒我给外婆打电话。"
    before, = requested_actions(query)
    proof = replace(_receipt(item=ITEM), action_goal_ids=(before.fingerprint(),))
    assert not receipt_gap(query, "已安排。", [proof])
    for revision in ["明天十点提醒我去医院。", query + "\n改成去医院。"]:
        assert receipt_gap(revision, "已安排。", [proof])


def test_schedule_title_and_execution_prompt_have_separate_roles():
    args = {"action": "add", "schedule": {
        "title": "喝水", "target": {"prompt": "提醒用户喝点水。"},
        "trigger": {"trigger_type": "once", "config": {"run_at": ITEM["remind_at"]}},
    }}
    payload = {"kind": "agent_task", "title": "喝水", "prompt": "提醒用户喝点水。"}

    def proof(**changes):
        return _receipt("schedule", args=args, schedule={**SCHEDULE, "target_payload": {**payload, **changes}})

    query = "明天上午十点提醒我“喝水”。"
    assert not receipt_gap(query, "设好了。", [proof()])
    assert receipt_gap(query, "设好了。", [proof(title="吃药")])
    assert receipt_gap(query, "设好了。", [proof(prompt="别的内容")])


@pytest.mark.parametrize(("question", "answer", "title"), [
    ("加个任务：明天提醒我妈体检。", "已添加明天的任务：提醒妈妈体检。未设置定时通知。", "提醒妈妈体检"),
    ("创建任务：提醒我的同事下周三交预算。", "已创建任务「提醒同事交预算」。", "提醒同事交预算"),
    ("新建待办：提醒我爸吃药，不要另外设置闹钟。", "已添加待办「提醒我爸吃药」，未设置闹钟。", "提醒我爸吃药"),
    ("创建一个待办：帮妈妈定一个5分钟计时器，不需要设置提醒。", "已创建待办，没有设置提醒。", "帮妈妈定一个5分钟计时器"),
    ("Create a task to remind my team tomorrow.", "Created the task “Remind the team,” due tomorrow.", "Remind the team"),
])
def test_task_activity_and_due_date_do_not_require_a_notification(question, answer, title):
    proof = _receipt(item={**ITEM, "title": title, "remind_at": None})
    assert [goal.kind for goal in requested_actions(question)] == ["task"]
    assert receipt_gap(question, answer, [proof]) is None
    assert receipt_gap(question, answer, [])
    for invented in ("已创建任务，并已设置提醒。", "已新建任务，我已设置提醒。", "Created the task, I have set the reminder."):
        assert receipt_gap(question, invented, [proof]) == "partial"


def test_claim_of_a_saved_task_needs_a_receipt_even_when_asking_about_the_time():
    question = "新建任务，明天提醒我交预算，具体时间先问我。"
    answer = "已新建任务「交预算」。明天几点提醒你？"
    assert receipt_gap(question, answer, []) == "unconfirmed"
    assert receipt_gap(question, "明天几点提醒你？", []) is None
    proof = _receipt(item={**ITEM, "title": "交预算", "remind_at": None})
    coverage = action_coverage(RunInstructions(question), [proof], reply=answer)
    assert coverage.gap is None
    assert [g.kind for g in coverage.verified] == ["task"]
    assert [g.kind for g in coverage.missing] == ["reminder"]
    assert receipt_gap(question, "已新建任务「别的事」。明天几点提醒你？", [proof]) == "partial"
    assert receipt_gap(question, "已新建任务，已设置提醒。还有别的事吗？", [proof]) == "partial"
    assert receipt_gap(question, "搞定了。还需要什么？", [proof]) == "partial"


@pytest.mark.asyncio
async def test_confirmed_progress_and_a_clarification_are_deliverable_as_partial():
    from magi.agent.execution.function_calling.run_journal import FunctionCallingRunJournal

    question = "新建任务，明天提醒我交预算，具体时间先问我。"
    reply = "已新建任务「交预算」。明天几点提醒你？"
    state = FunctionCallingStepState(
        messages=[], effective_system_prompt="system", tools=[], instructions=RunInstructions(question),
        tool_evidence=[_receipt(item={**ITEM, "title": "交预算", "remind_at": None})],
    )
    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content=reply),
        run_input=AgentRunRequest(turn=UserTurnInput(text=question), selected_tools=[], user_id="owner",
                                  system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT),
    )
    terminal = await FunctionCallingRunJournal(object()).record_terminal(state, outcome)
    assert terminal.content == reply
    assert terminal.delivery_status == "partial" and not terminal.succeeded


@pytest.mark.parametrize(("reply", "accepted"), [
    ("已设置提醒：09:05 喝水，09:15 起来走动。", True),
    ("已设置提醒，09:05 喝水，09:15 走动。", True),
    ("已设置提醒：\n09:05 喝水\n09:15 走动", True),
    ("Reminder set: 09:05 first, 09:15 second.", True),
    ("已设置提醒：09:15 走动，09:05 喝水。", True),
    ("已设置：5 分钟后（09:05）提醒你喝水，15 分钟后（09:15）提醒你走动。", True),
    ("已设置：5 分钟后提醒你喝水，10 分钟后提醒你走动。", False),
    ("已设置提醒：09:05 喝水，09:05 走动。", False),
    ("已设置提醒：09:05 喝水，09:16 走动。", False),
    ("已设置提醒：09:05 喝水，09:15 起来走动，09:30 去散步。", False),
])
def test_each_displayed_trigger_needs_its_own_reminder_receipt(reply, accepted):
    question = "5分钟后提醒我喝水，15分钟后提醒我走动。"
    rows = [
        _receipt(item={**ITEM, "title": title, "id": title, "remind_at": f"2030-12-31T09:{minute}:00+08:00"})
        for title, minute in (("喝水", "05"), ("走动", "15"))
    ]
    assert (receipt_gap(question, reply, rows) is None) is accepted
    assert receipt_gap(question, reply, rows[:1]) == "partial"


def test_clock_and_description_stay_with_their_own_claim():
    when = datetime.fromisoformat("2030-12-31T13:39:03+08:00")
    proof = replace(
        _receipt(item={**ITEM, "remind_at": when.isoformat(), "title": "准备汇报"}),
        created_at_ms=int(when.timestamp() - 300) * 1000,
    )
    assert not receipt_gap("五分钟后提醒我准备明天下午三点的汇报", "已设置提醒：今天13:39，提醒你准备明天下午三点的汇报。", [proof])
    assert receipt_gap("帮我安排一下。", "已设置提醒，15 分钟后提醒你。", [proof])
    assert receipt_gap("帮我安排一下。", "已设好提醒，13:49 去取快递。", [proof])


def test_creating_a_task_with_a_reminder_requires_both_readbacks():
    text = "创建一个任务：明天上午十点提醒我给外婆打电话。"
    assert [goal.kind for goal in requested_actions(text)] == ["task", "reminder"]
    assert receipt_gap(text, "已安排。", [_receipt(item=ITEM)]) is None
    assert receipt_gap(text, "已安排。", [_receipt(item=ITEM, reminders_pending=True)]) == "partial"
    assert receipt_gap(text, "已安排。", [_receipt("schedule", schedule=SCHEDULE)]) == "partial"


@pytest.mark.parametrize(("claim", "gap"), [
    ("Created the task “Delete outdated spreadsheets.”", None),
    ("Created the task: **Delete outdated spreadsheets**.", None),
    ("Created the task “Delete outdated spreadsheets”", None),
    ("Created the task “Delete current spreadsheets.”", "partial"),
])
def test_reply_typography_does_not_change_the_verified_task(claim, gap):
    item = {**ITEM, "title": "Delete outdated spreadsheets", "remind_at": None}
    proof = [_receipt(item=item)]
    assert receipt_gap("Create a task to delete outdated spreadsheets.", claim, proof) == gap
    assert receipt_gap("创建任务“Delete outdated spreadsheets.”", "Done.", proof)


@pytest.mark.parametrize(("claim", "gap"), [
    ("I’ll remind you at 1:53 p.m. to take a 5-minute break.", None),
    ("I’ll remind you at 1:53 PM to take a 5-minute break.", None),
    ("I’ll remind you at 13:53 to take a 5-minute break.", None),
    ("I’ll remind you at 1:53 a.m. to take a 5-minute break.", "partial"),
    ("I’ll remind you at 1:54 PM to take a 5-minute break.", "partial"),
])
def test_displayed_clock_is_independent_of_the_activity_duration(claim, gap):
    question = "20 minutes from now, remind me to take a 5-minute break."
    item = {**ITEM, "title": "Take a 5-minute break", "remind_at": "2031-01-01T13:53:04+08:00"}
    now = datetime.fromisoformat("2031-01-01T13:33:04+08:00")
    proof = replace(_receipt(item=item), created_at_ms=int(now.timestamp() * 1000))
    assert receipt_gap(question, claim, [proof]) == gap
    assert receipt_gap(question, "Done.", [_receipt(item=ITEM)])
