"""Exercise completed empty chat responses across the SDK and generation boundary."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from openai import AsyncOpenAI

from magi.agent.execution.function_calling import llm
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.task_budget import TaskBudgetExceeded, prepay_task_llm_calls, task_execution_budget_scope
from magi.control.cancel import EventCancelToken
from magi.control.run_control import CancellationRaised, null_run_control
from magi.llm.openai import OpenAIAdapter
from magi.llm.streaming_events import stream_scope


def _completion(message, *, streaming, finish="stop", choice_fields=None):
    base = {"id": "answer", "created": 1, "model": "test"}
    choice = {"index": 0, **(choice_fields or {})}
    if not streaming:
        return httpx.Response(200, json={
            **base, "object": "chat.completion",
            "choices": [{**choice, "message": {"role": "assistant", **message}, "finish_reason": finish}],
        })
    parts = [
        {**choice, "delta": message, "finish_reason": None},
        {"index": 0, "delta": {}, "finish_reason": finish},
    ]
    frames = [
        json.dumps({**base, "object": "chat.completion.chunk", "choices": [part]}) for part in parts
    ]
    return httpx.Response(
        200, text="".join(f"data: {frame}\n\n" for frame in frames),
        headers={"content-type": "text/event-stream"},
    )


async def _chat(
    streaming, first, *, finish="stop", choice_fields=None, second="recovered",
    budget=3, on_call=None, control=None, preset="chat",
):
    requests, events = [], []

    def serve(request):
        requests.append(json.loads(request.content))
        if on_call:
            on_call()
        if len(requests) == 1:
            return _completion(first, streaming=streaming, finish=finish, choice_fields=choice_fields)
        return _completion({"content": second}, streaming=streaming)

    async def emit(event):
        events.append(event)

    async with AsyncOpenAI(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(serve)),
    ) as client:
        adapter = OpenAIAdapter.__new__(OpenAIAdapter)
        adapter._model, adapter._provider = "test", "openai"
        adapter._provider_plan = adapter._provider_instance_id = adapter._base_url = None
        adapter._client = client
        host = FunctionCallingOrchestrator(SimpleNamespace(), llm_adapter=adapter)
        host.provider_bridge._operations._emit_usage_event = AsyncMock()
        async with task_execution_budget_scope(max_llm_calls=budget) as accounting:
            await prepay_task_llm_calls(2)
            async with stream_scope(emit if streaming else None):
                result = await host._call_llm_with_tools(
                    "system", [{"role": "user", "content": "Which one?"}],
                    [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}],
                    execution_preset=preset, control=control,
                )
        return result, requests, events, accounting.llm_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("second", ["recovered", ""])
async def test_only_one_extra_generation_for_a_blank_stop(monkeypatch, streaming, second):
    warnings = []
    monkeypatch.setattr(llm.logger, "warning", lambda msg, **kwargs: warnings.append(kwargs))
    result, requests, events, calls = await _chat(
        streaming, {"content": "  ", "reasoning": "internal"}, second=second,
    )
    assert result["content"] == second
    assert not result.get("tool_calls")
    assert calls == len(requests) == 2
    assert requests[0]["messages"] == requests[1]["messages"]
    assert requests[0]["tools"] == requests[1]["tools"]
    assert [item["reason"] for item in warnings] == ["blank_chat_retry"]
    if streaming:
        assert [e.step_label for e in events if e.kind == "text_reset"] == ["blank_chat_retry"]


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(("message", "finish", "extra"), [
    ({"content": "real answer"}, "stop", {}),
    ({"content": None, "refusal": "I cannot assist."}, "stop", {}),
    ({"content": None, "refusal": ""}, "stop", {}),
    ({"content": None}, "content_filter", {}),
    ({"content": None}, "stop", {"content_filter_results": {"blocked": True}}),
    ({"content": None, "safety": "blocked"}, "stop", {}),
    ({"content": None, "responses_replay": {}}, "stop", {}),
    ({"content": "<think>scrubbed</think>"}, "stop", {}),
])
async def test_do_not_retry_other_completions(streaming, message, finish, extra):
    result, requests, events, calls = await _chat(streaming, message, finish=finish, choice_fields=extra)
    assert len(requests) == calls == 1
    assert not any(e.kind == "text_reset" for e in events)
    if message.get("refusal"):
        assert result["content"] == message["refusal"]


@pytest.mark.asyncio
async def test_blank_retry_preserves_final_reservation_and_observes_cancellation():
    sent = []
    with pytest.raises(TaskBudgetExceeded):
        await _chat(False, {"content": None}, budget=2, on_call=lambda: sent.append(True))
    assert len(sent) == 1

    control = null_run_control()
    control.cancel_token = EventCancelToken()

    def cancel():
        sent.append(True)
        control.cancel_token.cancel("stopped")

    with pytest.raises(CancellationRaised):
        await _chat(True, {"content": None}, control=control, on_call=cancel)
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_workers_do_not_retry_blank_stops():
    _, requests, _, calls = await _chat(False, {"content": None}, preset="worker_agent")
    assert len(requests) == calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("arguments", ["{", '{"schedule":{"title":"Water"},"schedule":"null"}'])
async def test_invalid_native_arguments_are_rejected_without_retry(streaming, arguments):
    from magi.llm.provider_bridge.tool_protocol import UnexpectedToolCallError

    attempts = []
    with pytest.raises(UnexpectedToolCallError):
        await _chat(streaming, {"content": None, "tool_calls": [{
            "index": 0, "id": "call", "type": "function", "function": {"name": "lookup", "arguments": arguments},
        }]}, on_call=lambda: attempts.append(True))
    assert attempts == [True]


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(("message", "finish"), [
    ({"content": None, "function_call": {"name": "lookup", "arguments": "{"}}, "stop"),
    ({"content": None}, "tool_calls"),
])
async def test_unresolved_native_action_is_a_protocol_failure_without_retry(streaming, message, finish):
    from magi.llm.provider_bridge.tool_protocol import UnexpectedToolCallError

    attempts = []
    with pytest.raises(UnexpectedToolCallError):
        await _chat(streaming, message, finish=finish, on_call=lambda: attempts.append(True))
    assert attempts == [True]
