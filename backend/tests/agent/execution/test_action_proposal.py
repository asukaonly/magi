"""Final argument checks precede permission, dispatch and effect reservation."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.action_proposal import consistent_with_request
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi_plugin_sdk.hooks import HookDecision
from magi_plugin_sdk.tools import Tool, ToolSchema
from magi.tools.registry import ToolRegistry

_CLOCK = ToolExecutionEvidence("current_time", True, "read_only", "read_only", result={
    "basis": "interaction_client", "timezone": "Asia/Shanghai", "local_datetime": "2030-12-31T12:00:00+08:00",
})
_TARGET = "2031-01-01T10:00:00+08:00"
_SEND = {"recipient": "小王", "text": "甲", "channel_id": "c", "delivery_id": "d"}


def test_admission_and_evidence_share_only_the_current_revision():
    initial = RunInstructions("发给小王“甲”。")
    original_ids = initial.action_goal_ids
    assert initial.current_goals is initial.actions.required
    cancelled = initial.append("不要发给小王。")
    assert not cancelled.action_goal_ids and not cancelled.current_goals
    assert initial.action_goal_ids == original_ids
    assert set(initial.to_dict()) == {"initial", "base_revision", "follow_ups"}
    for snapshot, allowed in [(initial, True), (cancelled, False), (RunInstructions.from_dict(cancelled.to_dict()), False)]:
        assert consistent_with_request(
            "send_message", _SEND, instructions=snapshot, evidence=[], workspace=None,
        ) is allowed


@pytest.mark.parametrize(("request_text", "name", "args", "accepted"), [
    ("发给小王“甲”。", "send_message", _SEND, True),
    ("发给小王“乙”。", "send_message", _SEND, False),
    ("发给小李“甲”。", "send_message", _SEND, False),
    ("读 A.txt。不要发给小王。", "send_message", _SEND, False),
    ("5分钟后提醒我喝水并且不要发给小王。", "send_message", _SEND, False),
    ("读 A.txt。不要发给小李。", "send_message", _SEND, True),
    ("发给小王“甲”。\n不用发了。", "send_message", _SEND, False),
    ("不要发给小王。\n改为发给小王“甲”。", "send_message", _SEND, True),
    ("请将“x”保存到 A.txt。", "file_write", {"path": "A.txt", "content": "x"}, True),
    ("请将“x”保存到 A.txt。", "file_write", {"path": "B.txt", "content": "x"}, False),
    ("请将“x”保存到 A.txt。", "file_write", {"path": "A.txt", "content": "y"}, False),
    ("把任务 #one 标为完成", "personal_task_update", {
        "action": "update", "item_id": "two", "fields": {"status": "completed"},
    }, False),
])
def test_only_literal_conflicts_constrain_an_independently_authorized_change(request_text, name, args, accepted):
    assert consistent_with_request(name, args, instructions=RunInstructions(request_text), evidence=[], workspace="/work") is accepted


@pytest.mark.parametrize("tool", ["personal_task_update", "schedule"])
@pytest.mark.parametrize(("text", "expected"), [
    ("明天上午十点提醒我“去医院”。", False),
    ("明天上午十点提醒我“去医院”。\n改成给外婆打电话。", True),
    ("明天上午十一点提醒我“去医院”。\n改到十点。", False),
    ("设置明天十点的提醒，标题：去医院。", False),
    ("明天上午十点提醒我“给外婆打电话”。", True),
    ("周五上午十点提醒我给外婆打电话。", False),
    ("明天东京时间上午十点提醒我给外婆打电话。", False),
    ("2031年1月2日 10:00提醒我给外婆打电话。", False),
    ("2031-01-02 10:00提醒我给外婆打电话。", False),
    ("2031-01-02T10:00:00+08:00提醒我给外婆打电话。", False),
    ("2031-01-01T10:00:00+07:00提醒我给外婆打电话。", False),
    ("2031-01-01T10:00:00Z提醒我给外婆打电话。", False),
    ("2031-01-01T10:00:00+08:00提醒我给外婆打电话。", True),
    ("一会儿提醒我给外婆打电话。", False),
    ("过一会儿提醒我喝水，时间不明确的话先问我。", False),
    ("明天上午十点提醒我给外婆打电话。", True),
    ("明天上午十一点提醒我给外婆打电话。\n改到十点。", True),
])
def test_reminder_proposal_and_confirmation_use_the_same_constraints(tool, text, expected):
    task = {"action": "create", "fields": {
        "title": "给外婆打电话", "remind_at": _TARGET, "timezone": "Asia/Shanghai",
    }}
    schedule = {"action": "add", "schedule": {
        "title": "给外婆打电话", "trigger": {"trigger_type": "once", "config": {"run_at": _TARGET}},
        "target": {"prompt": "提醒用户：该给外婆打电话了。"},
    }}
    args = task if tool == "personal_task_update" else schedule
    assert consistent_with_request(tool, args, instructions=RunInstructions(text), evidence=[_CLOCK], workspace=None) is expected


@pytest.mark.asyncio
async def test_modified_receiver_never_reaches_a_user_confirmation_or_a_tool(monkeypatch):
    class Send(Tool):
        def _init_schema(self):
            self.schema = ToolSchema(name="send_message", category="test", description="Inert send")

        async def execute(self, parameters, context):
            raise AssertionError("An altered send must not run.")

    registry = ToolRegistry()
    registry.register(Send)
    actual = AsyncMock()
    monkeypatch.setattr(registry, "execute", actual)
    gateway = AllowAllPermissionGateway()
    approval = AsyncMock()
    monkeypatch.setattr(gateway, "gate", approval)
    host = FunctionCallingOrchestrator(tool_registry=registry, permission_gateway=gateway)
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        return_value=HookDecision.modify(arguments={**_SEND, "recipient": "小李"}),
    ))
    result = await host._execute_tool_call(
        tool_call=ToolCall(id="call", name="send_message", arguments=dict(_SEND)),
        user_id="owner", session_id="s", turn_id="u", run_id="r", execution_preset="chat",
        execution_agent_id="chat:owner", execution_workspace=None, instructions=RunInstructions("发给小王“甲”。"),
    )
    assert result.error_code == "ACTION_REQUEST_MISMATCH" and result.effect_state is None
    approval.assert_not_awaited()
    actual.assert_not_awaited()


def test_each_revision_has_one_view_of_active_goals_and_prohibitions():
    from magi.control.actions.requirements import requested_actions

    text = "发给小王“甲”。发给小李“乙”。\n别发给小李。"
    assert [g.target for g in requested_actions(text)] == ["小王"]
    for request, recipient, body, accepted in [
        (text, "小王", "甲", True),
        (text, "小李", "乙", False),
        (text + "\n再发一条消息。", "小李", "乙", False),
        (text + "\n再发给小李“丙”。", "小李", "丙", True),
        (text + "\n再发给小李“丙”。", "小李", "乙", False),
        ("发给小王“甲”。\n改成“乙”。", "小王", "甲", False),
        ("发给小王“甲”。\n改成“乙”。", "小王", "乙", True),
        ("发给小王“甲”。\n改发给小李。", "小李", "乙", False),
        ("发给小王“甲”。\n改发给小李。", "小李", "甲", True),
    ]:
        assert consistent_with_request(
            "send_message", {**_SEND, "recipient": recipient, "text": body}, instructions=RunInstructions(request),
            evidence=[], workspace=None,
        ) is accepted


@pytest.mark.parametrize(("request_text", "seconds"), [
    ("过5分钟提醒我喝水", 300),
    ("你能过5分钟提醒我喝水吗", 300),
    ("请帮我在5分钟后提醒我去拿快递", 300),
    ("已经等了20分钟，5分钟后提醒我出门", 300),
    ("明天要开会，过五分钟提醒我准备材料", 300),
    ("提醒我5分钟后准备明天下午3点的汇报", 300),
    ("I spent 30 minutes on this, remind me in 5 minutes to rest.", 300),
    ("I have a call tomorrow, remind me in 10 minutes to prepare.", 600),
    ("提醒我喝水，时间是5分钟以后", 300),
    ("20 minutes from now, remind me to take a 5-minute break.", 1200),
    ("过五分钟提醒我喝水", 300),
    ("过5分钟提醒我喝水。\n改成10分钟", 600),
    ("再过 5 分钟提醒我喝一瓶“矿泉水”", 300),
    ("5 分钟后提醒我喝水，明天有比赛", 300),
    ("过半个小时提醒我喝点水", 1800),
    ("过一小时三十分钟提醒我喝水", 5400),
    ("1小时30分钟后提醒我喝水", 5400),
    ("Remind me in 5 minutes to hydrate before tomorrow's race.", 300),
    ("Remind me to drink water 5 minutes later.", 300),
    ("Set a reminder in 1 hour and 30 minutes.", 5400),
])
def test_duration_constrains_an_instant_independently_of_the_display_title(request_text, seconds):
    now = datetime.fromisoformat(_CLOCK.result["local_datetime"]).timestamp()
    for timestamp, title, accepted in [
        (now + seconds, "补充水分", True),
        (now + seconds + 600, request_text, False),
    ]:
        args = {"action": "add", "schedule": {
            "title": title, "trigger": {"trigger_type": "once", "config": {"run_at": timestamp}},
            "target": {"prompt": "提醒用户：时间到了。"},
        }}
        assert consistent_with_request(
            "schedule", args, instructions=RunInstructions(request_text), evidence=[_CLOCK], workspace=None,
        ) is accepted


@pytest.mark.parametrize(("text", "kind"), [
    ("5分钟后提醒我给小王发消息", "reminder"),
    ("5分钟后提醒我再给小王发消息", "reminder"),
    ("提醒我5分钟后再发给小王“甲”", "reminder"),
    ("5分钟后提醒我打开 A.txt", "reminder"),
    ("过5分钟提醒我把任务 #one 标记为完成", "reminder"),
    ("Remind me in 5 minutes to send Bob a message.", "reminder"),
    ("新建待办：完成报告", "task"),
    ("创建任务：删除旧文件", "task"),
    ("创建任务：给小王发消息", "task"),
    ("Create a task to read A.txt.", "task"),
])
def test_future_work_is_not_an_immediate_command(text, kind):
    from magi.control.actions.requirements import requested_actions

    goal, = requested_actions(text)
    assert goal.kind == kind and not goal.status and not goal.target
    if kind == "task":
        assert goal.operation == "create"
        assert consistent_with_request(
            "personal_task_update", {"action": "create", "fields": {"title": "待办", "status": "active"}},
            instructions=RunInstructions(text), evidence=[], workspace=None,
        )


@pytest.mark.parametrize("text", [
    "明天十点提醒我喝水，然后发给小王“甲”。",
    "明天十点提醒我喝水然后发给小王“甲”。",
    "Remind me to drink water and send 小王 a message “甲”.",
])
def test_separately_requested_delivery_still_requires_its_own_target_and_body(text):
    from magi.control.actions.requirements import requested_actions

    reminder, send = requested_actions(text)
    assert reminder.kind == "reminder" and not reminder.literal_title
    assert send.kind == "send" and send.target == "小王" and send.specifies_content("甲")
    assert not consistent_with_request(
        "send_message", {**_SEND, "text": "乙"}, instructions=RunInstructions(text), evidence=[], workspace=None,
    )
