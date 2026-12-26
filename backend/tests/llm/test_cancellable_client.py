"""Unit tests for CancellableLLMClient."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import AsyncIterator, Iterable

import pytest

from magi.control.cancel import EventCancelToken
from magi.control.run_control import (
    RetractRequested,
    RetractSignal,
    null_run_control,
)
from magi.llm.cancellable_client import (
    CancellableLLMClient,
    CancellationRaised,
    RetractRaised,
)
from magi.llm.streaming_events import LLMStreamEvent


@dataclass
class _FakeBridgeResponse:
    content: str
    metadata: dict


class _FakeBridge:
    """Stub LLMProviderBridge that produces a configurable async stream.

    Optionally takes a list of per-chunk ``asyncio.Event``s — if supplied,
    ``chat_response_stream`` awaits the i-th event before yielding the i-th
    chunk. This lets tests drive race conditions deterministically.
    """

    def __init__(
        self,
        chunks: Iterable[str],
        delay_per_chunk: float = 0.0,
        chunk_gates: list[asyncio.Event] | None = None,
    ) -> None:
        self._chunks = list(chunks)
        self._delay = delay_per_chunk
        self._chunk_gates = chunk_gates
        self.chat_response_calls = 0
        self.chat_response_stream_calls = 0
        self.request_kwargs: dict = {}

    async def chat_response(self, **kwargs) -> _FakeBridgeResponse:
        self.chat_response_calls += 1
        self.request_kwargs = kwargs
        await asyncio.sleep(self._delay)
        return _FakeBridgeResponse(content="".join(self._chunks), metadata={})

    async def chat_response_stream(self, **kwargs) -> AsyncIterator[LLMStreamEvent]:
        self.chat_response_stream_calls += 1
        self.request_kwargs = kwargs
        for i, chunk in enumerate(self._chunks):
            if self._chunk_gates is not None and i < len(self._chunk_gates):
                await self._chunk_gates[i].wait()
            else:
                await asyncio.sleep(self._delay)
            yield LLMStreamEvent(kind="text_delta", text=chunk)


@pytest.mark.asyncio
async def test_call_returns_content_when_no_control_signals_set() -> None:
    bridge = _FakeBridge(chunks=["hello ", "world"])
    client = CancellableLLMClient(bridge=bridge)
    control = null_run_control()

    result = await client.call(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        control=control,
    )

    assert result.content == "hello world"
    assert bridge.chat_response_calls == 1


@pytest.mark.asyncio
async def test_stream_yields_chunks_when_no_control_signals_set() -> None:
    bridge = _FakeBridge(chunks=["a", "b", "c"])
    client = CancellableLLMClient(bridge=bridge)
    control = null_run_control()

    collected: list[str] = []
    async for event in client.stream(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
        control=control,
    ):
        if event.kind == "text_delta":
            collected.append(event.text or "")

    assert collected == ["a", "b", "c"]


@pytest.mark.asyncio
async def test_stream_raises_cancellation_when_cancel_token_fires_mid_stream() -> None:
    gates = [asyncio.Event() for _ in range(3)]
    bridge = _FakeBridge(chunks=["a", "b", "c"], chunk_gates=gates)
    cancel = EventCancelToken()
    control = null_run_control()
    control.cancel_token = cancel
    client = CancellableLLMClient(bridge=bridge)

    # Let the first chunk emit, then cancel, then unblock the second chunk
    # to give the client a chance to observe the signal at the loop top.
    gates[0].set()
    collected: list[str] = []
    with pytest.raises(CancellationRaised):
        async for event in client.stream(
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            control=control,
        ):
            if event.kind == "text_delta":
                collected.append(event.text or "")
            if len(collected) == 1:
                cancel.cancel(reason="user_request")
                gates[1].set()

    assert collected == ["a"]


@pytest.mark.asyncio
async def test_stream_raises_retract_when_retract_signal_fires_mid_stream() -> None:
    gates = [asyncio.Event() for _ in range(3)]
    bridge = _FakeBridge(chunks=["a", "b", "c"], chunk_gates=gates)
    retract = RetractSignal()
    control = null_run_control()
    control.retract_signal = retract
    client = CancellableLLMClient(bridge=bridge)

    gates[0].set()
    collected: list[str] = []
    with pytest.raises(RetractRaised) as excinfo:
        async for event in client.stream(
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            control=control,
        ):
            if event.kind == "text_delta":
                collected.append(event.text or "")
            if len(collected) == 1:
                retract.request(RetractRequested(reason="user_retract"))
                gates[1].set()

    assert collected == ["a"]
    assert excinfo.value.payload.reason == "user_retract"


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", [None, "user_request"])
async def test_call_checks_cancellation_reason_before_dispatch(reason) -> None:
    """Non-streaming calls cannot poll mid-flight, so we at least check
    once before sending the request."""
    bridge = _FakeBridge(chunks=["resp"])
    cancel = EventCancelToken()
    cancel.cancel(reason=reason)
    control = null_run_control()
    control.cancel_token = cancel
    client = CancellableLLMClient(bridge=bridge)

    with pytest.raises(CancellationRaised) as caught:
        await client.call(
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            control=control,
        )

    assert bridge.chat_response_calls == 0

    assert caught.value.reason == reason
    assert ("(no reason)" if reason is None else reason) in str(caught.value)


@pytest.mark.asyncio
async def test_simultaneous_retract_and_cancel_raises_retract() -> None:
    """When both retract and cancel are set, retract takes priority
    (it's the stronger signal — cancel keeps partial output, retract
    rolls it back). Pin this invariant against future refactors of
    _raise_if_signaled."""
    bridge = _FakeBridge(chunks=["x"])
    cancel = EventCancelToken()
    retract = RetractSignal()
    cancel.cancel(reason="user_request")
    retract.request(RetractRequested(reason="user_retract"))

    control = null_run_control()
    control.cancel_token = cancel
    control.retract_signal = retract
    client = CancellableLLMClient(bridge=bridge)

    with pytest.raises(RetractRaised) as excinfo:
        await client.call(
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            control=control,
        )
    assert excinfo.value.payload.reason == "user_retract"


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_chat_prompt_cancellation_reaches_provider_guard(streaming):
    from magi.chat.task_agent.prompt_service import ChatPromptService

    service = ChatPromptService()
    engine = service._llm_service
    bridge = _FakeBridge(chunks=["must not be requested"])
    engine._provider_bridge = bridge
    engine._cancellable_client = CancellableLLMClient(bridge=bridge)
    engine._llm = object()
    engine._llm_pool = None
    control = null_run_control()
    control.cancel_token = EventCancelToken()
    control.cancel_token.cancel(reason="user_request")
    with pytest.raises(CancellationRaised) as caught:
        if streaming:
            async for _ in service.call_llm_stream(
                system_prompt="sys", messages=[{"role": "user", "content": "hi"}], control=control
            ):
                pytest.fail("Cancelled prompt emitted a response")
        else:
            await service.call_llm(
                system_prompt="sys", messages=[{"role": "user", "content": "hi"}], control=control
            )
    assert caught.value.reason == "user_request"
    assert bridge.chat_response_calls == bridge.chat_response_stream_calls == 0


@pytest.mark.asyncio
async def test_task_agent_llm_service_with_control_aborts_on_cancel() -> None:
    """When control.cancel_token is set, TaskAgentLLMService.call(...,
    control=...) must surface the cancellation via the LLM error path
    (existing log_llm_response failure path is taken; the exception
    propagates)."""
    from magi.agent.task_agents.common.llm_service import TaskAgentLLMService

    service = TaskAgentLLMService(logger_name="test")
    # Inject the fake bridge + cancellable client so we don't need a
    # real LLM adapter.
    service._provider_bridge = _FakeBridge(chunks=["unused"])
    service._cancellable_client = CancellableLLMClient(bridge=service._provider_bridge)
    # Also short-circuit _resolve_llm so it doesn't try to rebuild.
    service._llm = object()  # any truthy non-None
    service._llm_pool = None

    cancel = EventCancelToken()
    cancel.cancel(reason="user_request")
    control = null_run_control()
    control.cancel_token = cancel

    with pytest.raises(CancellationRaised):
        await service.call(
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            control=control,
        )


@pytest.mark.asyncio
async def test_task_agent_llm_service_without_control_uses_legacy_path() -> None:
    """When control is omitted/None, TaskAgentLLMService routes via
    the existing provider_bridge.chat_response path (no cancellable
    client invoked)."""
    from magi.agent.task_agents.common.llm_service import TaskAgentLLMService

    service = TaskAgentLLMService(logger_name="test")
    bridge = _FakeBridge(chunks=["legacy ", "path"])
    service._provider_bridge = bridge
    service._cancellable_client = CancellableLLMClient(bridge=bridge)
    service._llm = object()
    service._llm_pool = None

    result = await service.call(
        system_prompt="sys",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert result == "legacy path"
    assert bridge.chat_response_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("controlled", [False, True])
async def test_direct_chat_service_leaves_generation_budget_to_adapter(streaming, controlled):
    from magi.agent.task_agents.common.llm_service import TaskAgentLLMService

    service = TaskAgentLLMService(logger_name="test")
    bridge = _FakeBridge(chunks=["complete"])
    service._provider_bridge = bridge
    service._cancellable_client = CancellableLLMClient(bridge=bridge)
    service._llm = object()
    control = null_run_control() if controlled else None
    if streaming:
        output = [event async for event in service.call_stream(system_prompt="system", messages=[], control=control)]
        assert "".join(event.text or "" for event in output) == "complete"
    else:
        assert await service.call(system_prompt="system", messages=[], control=control) == "complete"
    assert "max_tokens" not in bridge.request_kwargs


@pytest.mark.asyncio
async def test_stream_interrupted_without_a_first_event() -> None:
    started = asyncio.Event()
    closed = asyncio.Event()

    class HeldBridge(_FakeBridge):
        async def chat_response_stream(self, **kwargs) -> AsyncIterator[LLMStreamEvent]:
            started.set()
            try:
                await asyncio.Event().wait()
                yield LLMStreamEvent(kind="text_delta", text="stale")
            finally:
                closed.set()

    client = CancellableLLMClient(bridge=HeldBridge([]))
    control = null_run_control()
    control.cancel_token = EventCancelToken()
    source = client.stream(system_prompt="system", messages=[], control=control)
    first = asyncio.create_task(anext(source))
    await asyncio.wait_for(started.wait(), 1)
    control.cancel_token.cancel()
    with pytest.raises(CancellationRaised):
        await asyncio.wait_for(first, 1)
    assert closed.is_set()
