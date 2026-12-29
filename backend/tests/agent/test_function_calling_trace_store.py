from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List, Optional
from sqlite3 import OperationalError
from unittest.mock import AsyncMock

import pytest
from agent.agent_run_helpers import StubToolNames, run_agent

from magi.agent.execution.function_calling import (
    FunctionCallingOrchestrator,
    ToolCall,
    ToolCallResult,
)
from magi.llm.base import LLMAdapter
from magi.runtime_trace.ids import iteration_span_id, tool_span_id
from magi.runtime_trace.store import RuntimeTraceStore
from magi.agent.turn_input import UserTurnInput


class _DummyLLMAdapter(LLMAdapter):
    def __init__(self) -> None:
        self._model = "dummy-model"

    async def generate(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        _ = (prompt, max_tokens, temperature, kwargs)
        return ""

    async def generate_stream(
        self,
        prompt: str,
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        _ = (prompt, max_tokens, temperature, kwargs)
        if False:
            yield ""

    async def chat(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> str:
        _ = (messages, max_tokens, temperature, kwargs)
        return ""

    async def chat_stream(
        self,
        messages: List[Dict[str, str]],
        max_tokens: Optional[int] = None,
        temperature: float = 0.7,
        **kwargs,
    ) -> AsyncIterator[str]:
        _ = (messages, max_tokens, temperature, kwargs)
        if False:
            yield ""

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def provider_name(self) -> str:
        return "openai"


class _DummyToolRegistry(StubToolNames):
    def is_skill(self, name: str) -> bool:
        _ = name
        return False

    def get_tool_info(self, name: str) -> dict[str, Any] | None:
        return {
            "name": name,
            "description": "test tool",
            "input_schema": {"type": "object", "properties": {}, "required": []},
        }

    def get_tool(self, name: str) -> Any:
        schema = SimpleNamespace(
            name=name,
            effect_class="read_only",
            effect_replay_policy="read_only",
            dangerous=False,
            requires_auth=False,
            metadata={},
        )
        return SimpleNamespace(get_schema=lambda: schema)


@pytest.fixture
async def runtime_trace_store(runtime_paths_with_schema):
    store = RuntimeTraceStore(
        db_path=str(runtime_paths_with_schema.runtime_trace_db_path)
    )
    await store.initialize()
    try:
        yield store
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_execute_with_tools_persists_iteration_llm_and_tool_rows(
    runtime_trace_store: RuntimeTraceStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orchestrator = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_DummyToolRegistry(),  # type: ignore[arg-type]
        runtime_trace_store=runtime_trace_store,
    )
    llm_responses = [
        {
            "tool_calls": [
                ToolCall(
                    id="call-1",
                    name="web-search",
                    arguments={"query": "Hangzhou news"},
                )
            ],
            "llm_trace": {
                "provider": "openai",
                "model": "gpt-test",
                "input_tokens": 120,
                "output_tokens": 28,
                "duration_ms": 840,
            },
        },
        {
            "content": "final answer",
            "llm_trace": {
                "provider": "openai",
                "model": "gpt-test",
                "input_tokens": 64,
                "output_tokens": 18,
                "duration_ms": 320,
            },
        },
    ]

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return llm_responses.pop(0)

    async def _fake_execute_tool_call(**kwargs):  # type: ignore[no-untyped-def]
        tool_call = kwargs["tool_call"]
        return ToolCallResult(
            tool_call_id=tool_call.id,
            tool_name=tool_call.name,
            success=True,
            data={"headline": "ok"},
            execution_time=0.25,
        )

    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", _fake_call_llm_with_tools)
    monkeypatch.setattr(orchestrator, "_execute_tool_call", _fake_execute_tool_call)

    outcome = await run_agent(orchestrator,
        turn=UserTurnInput(text="search Hangzhou news", attachments=[], user_id=None, session_id=None),
        system_prompt="You are helpful.",
        selected_tools=["web-search"],
        user_id="local_user",
        session_id="session-1",
        turn_id="turn-1",
        run_id="chosen-run",
        conversation_history=[],
        intent="news_query",
        execution_agent_id="chat:local_user",
    )

    iteration_one = await runtime_trace_store.get_span(iteration_span_id("chosen-run", 1))
    iteration_two = await runtime_trace_store.get_span(iteration_span_id("chosen-run", 2))
    identity = tool_span_id("chosen-run", 1, "call-1")
    tool_span = await runtime_trace_store.get_span(identity)
    tool_call = await runtime_trace_store.get_tool_call(identity)
    events = await runtime_trace_store.list_run_events("chosen-run")
    assert [row["payload"]["span_id"] for row in events if row["event_type"] == "tool_result"] == [identity]

    assert outcome.status == "completed"
    assert outcome.content == "final answer"
    assert iteration_one is not None
    assert iteration_one.node_type == "iteration"
    assert iteration_one.status == "completed"
    assert iteration_two is not None
    assert iteration_two.status == "completed"
    assert tool_span is not None
    assert tool_span.run_id == iteration_one.run_id == iteration_two.run_id == "chosen-run"
    assert tool_span.parent_span_id == iteration_one.span_id
    assert tool_span.node_type == "tool_call"
    assert tool_call is not None
    assert tool_call.tool_name == "web-search"
    assert tool_call.success is True


@pytest.mark.asyncio
@pytest.mark.parametrize("failed_write", ["upsert_span", "upsert_tool_call"])
async def test_diagnostic_failure_preserves_tool_result_and_final_answer(
    runtime_trace_store: RuntimeTraceStore,
    monkeypatch: pytest.MonkeyPatch,
    failed_write: str,
) -> None:
    monkeypatch.setattr(runtime_trace_store, failed_write, AsyncMock(
        side_effect=OperationalError("trace database is locked"),
    ))
    orchestrator = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_DummyToolRegistry(),
        runtime_trace_store=runtime_trace_store,
    )
    monkeypatch.setattr(orchestrator, "_call_llm_with_tools", AsyncMock(side_effect=[
        {"tool_calls": [ToolCall(id="read", name="web-search", arguments={"query": "news"})]},
        {"content": "A complete answer based on the search result."},
    ]))
    execute_tool = AsyncMock(return_value=ToolCallResult(
        tool_call_id="read", tool_name="web-search", success=True, data={"headline": "news"},
    ))
    monkeypatch.setattr(orchestrator, "_execute_tool_call", execute_tool)

    outcome = await run_agent(
        orchestrator,
        turn=UserTurnInput(text="Find news", attachments=[], user_id=None, session_id=None),
        system_prompt="You are helpful.", selected_tools=["web-search"],
        user_id="local_user", session_id="session-1", turn_id="turn-1",
        conversation_history=[], execution_agent_id="chat:local_user",
    )

    execute_tool.assert_awaited_once()
    assert outcome.status == "completed"
    assert outcome.content == "A complete answer based on the search result."


@pytest.mark.asyncio
async def test_only_the_returned_attempt_enriches_a_durable_model_step(
    runtime_trace_store: RuntimeTraceStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from magi.llm import OpenAIAdapter
    from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService
    from magi.runtime_trace.contracts import TraceTurnRecord
    from magi.runtime_trace.ids import model_span_id
    from magi.runtime_trace.subscribers.runtime_trace_subscriber import RuntimeTraceSubscriber
    from magi.runtime_trace.writer import RuntimeTraceWriter

    bus = SimpleNamespace(publish=AsyncMock())
    subscriber = RuntimeTraceSubscriber(event_bus=bus, trace_store=runtime_trace_store)
    bus.publish.side_effect = subscriber._on_span_completed
    monkeypatch.setattr("magi.runtime_trace.span_publisher.resolve_event_bus", lambda fallback: bus)
    attempts = []

    async def respond(self, request):
        assert request.url.host == "test.invalid"
        attempts.append(request)
        text = "final observation" if len(attempts) > 1 else ""
        return httpx.Response(200, request=request, json={
            "id": "synthetic", "object": "chat.completion", "created": 1, "model": "test-model",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": len(attempts), "total_tokens": 12 + len(attempts)},
        })

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    adapter = OpenAIAdapter(api_key="offline", model="test-model", base_url="https://test.invalid")
    host = FunctionCallingOrchestrator(
        llm_adapter=adapter, tool_registry=_DummyToolRegistry(), runtime_trace_store=runtime_trace_store,
    )
    owner = dict(user_id="local_user", session_id="session", turn_id="turn")
    await RuntimeTraceWriter(runtime_trace_store).record_turn(TraceTurnRecord(
        **owner, trace_id="trace:turn", status="running", mode="agent_run",
    ))
    async with adapter._client:
        result = await run_agent(
            host, turn=UserTurnInput(text="Please reply"), system_prompt="You are helpful.",
            selected_tools=["web-search"], run_id="durable", conversation_history=[], **owner,
        )
    await subscriber.drain()
    assert result.content == "final observation"
    assert len(attempts) == 2
    events = await runtime_trace_store.list_run_events("durable")
    dispatches = [row["payload"] for row in events if row["event_type"] == "model_attempt"]
    assert len(dispatches) == 2
    spans = [model_span_id(dispatch) for dispatch in dispatches]
    assert [call.args[0].data.span_id for call in bus.publish.await_args_list] == spans
    reader = ChatTraceReadService(db_path=Path(runtime_trace_store.db_path))
    value = await reader.aget_trace_snapshot(**owner)
    assert value is not None
    node, = value.root.children[0].children
    assert node.metadata["span_id"] == spans[1] != spans[0]
    assert node.metadata["response_preview"] == "final observation"
    assert value.context_sent is not None and value.context_sent["model"] == "test-model"
    from magi.runtime_trace.context_sent import ModelInputRef, get_context_sent_store
    cache = get_context_sent_store()
    assert cache.get(ModelInputRef("local_user", "session", "turn", "durable", spans[0])) is None
    assert cache.get(ModelInputRef("local_user", "session", "turn", "durable", spans[1])) == value.context_sent
    assert node.metadata["output_tokens"] == 2
    assert (node.metadata["attempt_index"], node.metadata["retry_count"], node.metadata["iteration"]) == (2, 1, 1)
    parent = await runtime_trace_store.get_span(node.metadata["parent_span_id"])
    assert parent is not None and parent.run_id == "durable"
    assert parent.node_type == "iteration" and parent.iteration == 1
    for index, span_id in enumerate(spans, 1):
        recorded = await runtime_trace_store.get_span(span_id)
        assert recorded is not None
        assert recorded.run_id == parent.run_id
        assert recorded.parent_span_id == parent.span_id
        assert (recorded.attempt_index, recorded.retry_count, recorded.iteration) == (index, index - 1, 1)


@pytest.mark.asyncio
async def test_run_steps_do_not_overwrite_another_branch_of_the_same_turn(
    runtime_trace_store: RuntimeTraceStore, monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(), tool_registry=_DummyToolRegistry(), runtime_trace_store=runtime_trace_store,
    )
    for run_id in ("left", "right"):
        monkeypatch.setattr(host, "_call_llm_with_tools", AsyncMock(side_effect=[
            {"tool_calls": [ToolCall(id="read", name="web-search", arguments={"query": run_id})]},
            {"content": "Read result."},
        ]))
        monkeypatch.setattr(host, "_execute_tool_call", AsyncMock(return_value=ToolCallResult(
            tool_call_id="read", tool_name="web-search", success=True, data={"headline": run_id},
        )))
        result = await run_agent(
            host, turn=UserTurnInput(text="Find news"), system_prompt="You are helpful.",
            selected_tools=["web-search"], user_id="owner", session_id="session", turn_id="shared",
            run_id=run_id, conversation_history=[], execution_agent_id=f"agent-{run_id}",
        )
        assert result.status == "completed"

    for run_id in ("left", "right"):
        step = await runtime_trace_store.get_span(iteration_span_id(run_id, 1))
        observation = await runtime_trace_store.get_span(tool_span_id(run_id, 1, "read"))
        assert step is not None and observation is not None
        assert step.run_id == observation.run_id == run_id
        assert step.execution_agent_id == f"agent-{run_id}"
        assert observation.parent_span_id == step.span_id
        assert observation.result_preview == str({"headline": run_id})
