"""End-to-end ordinary chat turns with model-selected memory calls."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.run_inputs import scripted_control

from magi.agent.execution.initial_read import InitialRead
from magi.chat.task_agent.record_answer import render_record_answer

from agent.agent_run_helpers import run_agent
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall, ToolCallResult
from magi.agent.execution.task_budget import task_execution_budget_scope
from magi.agent.turn_input import UserTurnInput
from magi.core.chat_expression import ChatExpressionStreamBuffer
from magi.i18n import language_context
from magi.llm.streaming_events import stream_scope
from magi.tools.builtin.memory_query_tool import MemoryQueryTool
from magi.tools.registry import ToolRegistry


@pytest.fixture
def chat(monkeypatch):
    registry = ToolRegistry()
    registry.register(MemoryQueryTool)
    host = FunctionCallingOrchestrator(
        tool_registry=registry, llm_adapter=SimpleNamespace(model_name="fake", provider_name="fake"),
    )
    monkeypatch.setattr("magi.events.tracing._resolve_event_bus", lambda: None)
    host._call_llm_with_tools = AsyncMock()
    host._call_llm_without_tools = AsyncMock()
    host._execute_tool_call = AsyncMock()
    with language_context("zh-CN"):
        yield host


async def run(chat, *, max_iterations=4):
    return await run_agent(
        chat,
        turn=UserTurnInput(text="冬季轮渡在哪里？", attachments=[], user_id="owner", session_id="s"),
        system_prompt="system prompt", selected_tools=["memory_query"], user_id="owner",
        session_id="s", turn_id="turn", max_iterations=max_iterations,
    )


def request(call_id="call-1"):
    return {
        "assistant_message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": call_id, "type": "function",
                            "function": {"name": "memory_query", "arguments": '{"query":"冬季轮渡"}'}}],
        },
        "tool_calls": [ToolCall(id=call_id, name="memory_query", arguments={"query": "冬季轮渡"})],
    }


def reply(content):
    return {"content": content, "assistant_message": {"role": "assistant", "content": content}}


@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "display"), [
    ("EXECUTION_ERROR", "失败"), ("TIMEOUT", "超时"), ("PERMISSION_DENIED", "权限"),
    ("CAPABILITY_UNAVAILABLE", "无法使用"), ("local_retrieval_timeout", "超时"), ("memory_changed", "已作废"),
])
async def test_no_guess_after_a_failed_model_selected_query(chat, code, display):
    chat._call_llm_with_tools.side_effect = [request(), reply("你说过在假码头")]
    if code.isupper():
        result = ToolCallResult("call-1", "memory_query", False, error="failure", error_code=code)
    else:
        data = {"recall": {"status": "not_found", "findings": [], "coverage": {"reason": code}}}
        result = ToolCallResult("call-1", "memory_query", True, data=data)
    chat._execute_tool_call.return_value = result
    messages = []

    async def collect(event):
        if event.kind == "text_delta":
            messages.append(event.text)

    async with stream_scope(collect):
        outcome = await run(chat)
    assert outcome.status == "blocked" and display in outcome.content
    assert outcome.delivery_status == "none" and not outcome.succeeded
    assert messages == [outcome.content] and "假码头" not in outcome.content
    chat._execute_tool_call.assert_awaited_once()
    chat._call_llm_with_tools.assert_awaited_once()
    chat._call_llm_without_tools.assert_not_awaited()


@pytest.mark.asyncio
async def test_successful_evidence_survives_a_second_failed_query(chat):
    chat._call_llm_with_tools.side_effect = [request(), request("call-2"), reply("第一条记录提到了青鹭码头")]
    data = {"recall": {"status": "found", "findings": [{"statement": "青鹭码头"}]}}
    chat._execute_tool_call.side_effect = [
        ToolCallResult("call-1", "memory_query", True, data=data),
        ToolCallResult("call-2", "memory_query", False, error_code="EXECUTION_ERROR"),
    ]
    outcome = await run(chat)
    assert outcome.succeeded and "青鹭码头" in outcome.content
    assert chat._call_llm_with_tools.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [
    "memory_query",
    'memory_query({"query":"码头"})',
    '<tool_call>memory_query<arg_key>query</arg_key><arg_value>码头</arg_value></tool_call>',
    '{"name":"memory_query","arguments":{"query":"码头"}}',
    '{"tool_calls":[{"function":{"name":"memory_query","arguments":"{}"}}]}',
    '```json\n{"tool":"memory_query","query":"码头"}\n```',
])
async def test_printing_a_call_neither_runs_it_nor_reaches_the_chat_bubble(chat, raw):
    for split in range(len(raw) + 1):
        buffer = ChatExpressionStreamBuffer()
        assert buffer.feed(raw[:split]) + buffer.feed(raw[split:]) + buffer.flush() == ""
    chat._call_llm_with_tools.return_value = reply(raw)
    outcome = await run(chat)
    assert "可核实" in outcome.content and "memory_query" not in outcome.content
    chat._execute_tool_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_printed_fallback_response_is_guarded(chat):
    chat._call_llm_without_tools.return_value = reply('{"name":"memory_query","arguments":{}}')
    async with task_execution_budget_scope(max_llm_calls=1):
        outcome = await run(chat)
    assert "可核实" in outcome.content
    chat._execute_tool_call.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", [
    '工具 memory_query 可以查找记录。', '{"result":"memory_query"}', 'memory_query is a read-only tool.',
    'Here is an example: {"name":"memory_query","arguments":{"query":"demo"}}',
])
async def test_ordinary_prose_and_json_are_unchanged(chat, text):
    buffer = ChatExpressionStreamBuffer()
    assert "".join(buffer.feed(char) for char in text) + buffer.flush() == text
    chat._call_llm_with_tools.return_value = reply(text)
    assert (await run(chat)).content == text
    chat._execute_tool_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_provider_parsed_plain_text_cannot_authorize_a_lookup(chat):
    from magi.agent.execution.function_calling.llm_invocation import ProviderCallResult
    from magi.agent.execution.function_calling.llm_payloads import build_llm_response_payload
    from magi.config.models import ThinkingDepth
    from magi.llm.provider_bridge import ProviderResponse

    parsed = ProviderResponse(
        content="<tool_call>memory_query<arg_key>query</arg_key><arg_value>private</arg_value></tool_call>"
    )
    assert not parsed.tool_calls and not parsed.content
    chat._call_llm_with_tools.return_value = build_llm_response_payload(
        call=ProviderCallResult(parsed, streamed=False, span_id=None), effective_depth=ThinkingDepth.NONE,
        context_compactor=SimpleNamespace(record_input_tokens=lambda _: None, get_usage=lambda: None),
        duration_ms=1, model=SimpleNamespace(model_name="fake", provider_name="fake"),
    )
    outcome = await run(chat)
    assert "可核实" in outcome.content
    chat._execute_tool_call.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unsolicited_native_tool_call_cannot_bypass_a_blocked_turn(chat):
    chat._call_llm_with_tools.side_effect = [request(), reply("好的，不会查找。")]
    result = await run_agent(
        chat,
        turn=UserTurnInput(text="不要查我的记录", attachments=[], user_id="owner", session_id="s"),
        system_prompt="system prompt", selected_tools=[], allow_memory_lookup=False, user_id="owner",
        session_id="s", turn_id="turn", max_iterations=3,
    )
    chat._execute_tool_call.assert_not_awaited()
    assert result.succeeded and "不会查找" in result.content


@pytest.mark.asyncio
@pytest.mark.parametrize("explicit", [True, False])
async def test_follow_up_decline_disables_host_and_model_reads(chat, explicit):
    from magi.control.run_control import RunInputMessage

    control, inputs = scripted_control()
    inputs.append(RunInputMessage(content="先别查我的记录。"))
    chat._call_llm_with_tools.side_effect = [request(), reply("好的，不会查找。")]
    result = await run_agent(
        chat, control=control, system_prompt="system prompt", selected_tools=["memory_query"],
        turn=UserTurnInput(text="我上次坐船是在哪？", attachments=[], user_id="owner", session_id="s"),
        initial_read=InitialRead("我上次坐船是在哪？", render_record_answer if explicit else None),
        user_id="owner", session_id="s", turn_id="turn", max_iterations=3,
    )
    chat._execute_tool_call.assert_not_awaited()
    if explicit:
        chat._call_llm_with_tools.assert_not_awaited()
        assert result.status == "cancelled"
    else:
        assert result.succeeded and "不会查找" in result.content
        assert not chat._call_llm_with_tools.await_args_list[0].kwargs["tools"]


@pytest.mark.asyncio
@pytest.mark.parametrize("withdrawal", [
    "Don't use my records.", "别查了。", "先别再看邮件了。", "Stop searching.", "Stop checking my inbox.",
])
async def test_follow_up_withdrawal_stops_pending_read_before_generation(chat, withdrawal):
    from magi.control.run_control import RunInputMessage

    control, inputs = scripted_control()

    async def deliver_and_decline(*, tool_call, **kwargs):
        inputs.append(RunInputMessage(content=withdrawal))
        return ToolCallResult(tool_call.id, tool_call.name, True, data={
            "recall": {"status": "found", "findings": [{"statement": "Private ferry."}]},
        })

    chat._call_llm_with_tools.return_value = reply("This answer must not run.")
    chat._execute_tool_call.side_effect = deliver_and_decline
    result = await run_agent(
        chat, control=control, system_prompt="system prompt", selected_tools=["memory_query"],
        turn=UserTurnInput(text="Where did I board the ferry?", attachments=[], user_id="owner", session_id="s"),
        initial_read=InitialRead("Where did I board the ferry?"), user_id="owner", session_id="s", turn_id="turn", max_iterations=3,
    )
    chat._execute_tool_call.assert_awaited_once()
    chat._call_llm_with_tools.assert_not_awaited()
    assert result.status == "cancelled" and not result.message_payload and not result.content


@pytest.mark.asyncio
async def test_printed_arguments_do_not_erase_native_calls():
    from magi.agent.execution.function_calling.required_recall import guard_printed_lookup

    assistant = {"role": "assistant", "content": [
        {"type": "thinking", "signature": "ok"},
        {"type": "text", "text": "memory_query(private)"},
        {"type": "tool_use", "id": "a", "name": "lookup", "input": {}},
    ]}
    response = {"content": "memory_query(private)", "assistant_message": assistant, "tool_calls": [object()]}
    await guard_printed_lookup(response)
    assert response["content"] == ""
    assert response["assistant_message"]["content"] == [assistant["content"][0], assistant["content"][2]]
