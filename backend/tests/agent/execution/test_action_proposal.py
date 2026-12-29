"""Final argument checks precede permission, dispatch and effect reservation."""

from __future__ import annotations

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


@pytest.mark.parametrize(("request_text", "name", "args", "accepted"), [
    ("发给小王“甲”。", "send_message", _SEND, True),
    ("发给小王“乙”。", "send_message", _SEND, False),
    ("发给小李“甲”。", "send_message", _SEND, False),
    ("读 A.txt。不要发给小王。", "send_message", _SEND, False),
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
    assert consistent_with_request(name, args, user_input=request_text, evidence=[], workspace="/work") is accepted


@pytest.mark.parametrize("tool", ["personal_task_update", "schedule"])
@pytest.mark.parametrize(("text", "expected"), [
    ("明天上午十点提醒我去医院。", False),
    ("周五上午十点提醒我给外婆打电话。", False),
    ("明天东京时间上午十点提醒我给外婆打电话。", False),
    ("一会儿提醒我给外婆打电话。", False),
    ("明天上午十点提醒我给外婆打电话。", True),
    ("明天上午十一点提醒我给外婆打电话。\n改到十点。", True),
])
def test_reminder_proposal_and_confirmation_use_the_same_constraints(tool, text, expected):
    task = {"action": "create", "fields": {
        "title": "给外婆打电话", "remind_at": _TARGET, "timezone": "Asia/Shanghai",
    }}
    schedule = {"action": "add", "schedule": {
        "trigger": {"trigger_type": "once", "config": {"run_at": _TARGET}}, "target": {"prompt": "给外婆打电话"},
    }}
    args = task if tool == "personal_task_update" else schedule
    assert consistent_with_request(tool, args, user_input=text, evidence=[_CLOCK], workspace=None) is expected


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
            "send_message", {**_SEND, "recipient": recipient, "text": body}, user_input=request,
            evidence=[], workspace=None,
        ) is accepted
