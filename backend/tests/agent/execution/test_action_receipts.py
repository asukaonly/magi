"""Direct action claims require a matching, settled receipt in this run."""

from __future__ import annotations

from datetime import datetime

import pytest

from magi.agent.execution.action_binding import bind_actions
from magi.agent.execution.action_claims import requested_actions
from magi.agent.execution.action_receipts import receipt_gap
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


def _receipt(tool="personal_task_update", *, ok=True, effect="external_write", args=None, **result):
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
                           user_id="owner", session_id="s", workspace="/work")
    return ToolExecutionEvidence(tool_name=tool, success=ok, effect_class=effect,
                                 replay_policy="reconcilable", result=result, action_receipts=actions,
                                 created_at_ms=int(REFERENCE * 1000))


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
    assert _check(_receipt("schedule", schedule=SCHEDULE)).complete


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
    assert receipt_gap(ask, answer, []) is None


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
    assert receipt_gap(request_text, response, []) is None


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
        policy=CompletionPolicy(), evidence=evidence, user_input=question, final_response=proposal, repair_iterations=0,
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
                                         user_input=query, final_response=claim)
    assert decision.reason_code == "missing_action_receipt"
    message = blocked_outcome_message(decision, claim, user_input=query, evidence=rows)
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
    import hashlib

    path = str(tmp_path.resolve() / "report.md")
    receipt = _receipt("file_write", args=dict(path=path, content="Hello"), effect="local_write", path=path,
                       readback_verified=True, mode="overwrite",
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
    text = blocked_outcome_message(decision, "All done!", user_input="Submit the report", evidence=evidence)
    assert "All done" not in text and "retrying" in text


def test_corrected_time_preserves_the_requested_day_and_independent_action():
    text = "帮我设置明天北京时间早上九点的提醒。\n改到上午十点。\n再发条消息给小王。"
    assert receipt_gap(text, "已设置。", [_receipt(item=ITEM)]) == "partial"
    assert not receipt_gap(text, "已设置并发出了。", [_receipt(item=ITEM), _send("小王")])
    assert receipt_gap(text, "已设置。", [_receipt(item={**ITEM, "remind_at": "2031-01-02T10:00:00+08:00"})])


@pytest.mark.asyncio
async def test_full_file_claim_requires_every_displayed_range_from_one_revision(tmp_path):
    from magi.agent.execution.action_receipts import action_coverage
    from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
    from magi.agent.execution.function_calling.types import ToolCallResult
    from magi.tools.builtin.file_read_tool import FileReadTool
    from magi.tools.schema import ToolExecutionContext

    path = tmp_path / "A.txt"
    path.write_bytes(("🙂\r\n" * 380).encode())
    context = ToolExecutionContext(agent_id="chat", workspace=str(tmp_path))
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
    assert action_coverage(question, [first]).missing
    pages = [first]
    while not pages[-1].action_receipts[0].complete:
        assert len(pages) < 20
        pages.append(await read(pages[-1].action_receipts[0].range_end))
    assert len(pages) >= 3
    assert action_coverage(question, pages[-1:]).missing
    assert action_coverage(question, [pages[0], *pages[2:]]).missing
    assert action_coverage(question, pages, refs=(pages[-1].tool_call_id,)).missing
    assert action_coverage(question, pages, refs=tuple(page.evidence_id for page in pages)).verified
    assert action_coverage(question, list(reversed(pages))).verified
    path.write_bytes(b"y" * path.stat().st_size)
    assert action_coverage(question, [*pages[:-1], await read(pages[-1].action_receipts[0].offset)]).missing


def test_extraction_limit_cannot_count_as_a_full_attachment_read():
    from magi.agent.execution.action_receipts import action_coverage

    receipt = _receipt(
        "read_chat_attachment", effect="read_only", args={"attachment_id": "a"},
        attachment={"attachment_id": "a", "original_name": "A.txt"}, content_kind="text",
        version="rev", offset=0, total_chars=2, text="你好", source_truncated=True, is_complete=True,
    )
    assert action_coverage("请读取整个文件 A.txt 的全文", [receipt]).missing

@pytest.mark.parametrize("uncertain", [False, True])
def test_exhausted_budget_reports_only_verified_goals_and_pending_actions(uncertain):
    from dataclasses import replace
    from magi.agent.execution.function_calling.responses import exhausted_task_outcome
    from magi.agent.execution.tool_effects import ToolEffectState

    query = "帮我设个2031年1月1日北京时间上午十点给外婆打电话的提醒。再帮我发条消息给小王。"
    records = [replace(_receipt(item=ITEM, private="private diagnostic"), effect_state=ToolEffectState.SUCCEEDED)]
    if uncertain:
        records.append(replace(_receipt("send_message", ok=False), effect_state=ToolEffectState.UNCERTAIN))
    outcome = exhausted_task_outcome(user_input=query, evidence=records, iteration=3, failures=[])
    assert outcome.effects.applied == 1
    assert outcome.effects.uncertain == int(uncertain)
    assert outcome.delivery_status == ("uncertain" if uncertain else "partial")
    assert not outcome.succeeded and "额度已用完" in outcome.content
    assert "已核实" in outcome.content and "还没核实 发送消息 小王" in outcome.content
    assert "private" not in outcome.content
    assert ("避免重复操作" in outcome.content) == uncertain
