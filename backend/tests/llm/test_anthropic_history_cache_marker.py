"""Anthropic rolling history cache breakpoint (#110 / #100 follow-up).

After dynamic context moved out of the system prompt into typed messages, the
system head + accepted conversation history form a byte-stable prefix.
DashScope auto-caches such a prefix implicitly, but Anthropic requires an
explicit ``cache_control`` marker. We place a rolling ``ephemeral`` breakpoint
on the message *before* the working-context message — the stable history
boundary that is reusable across turns — so older history caches while the
volatile per-turn context (and the current question) stays uncached.
"""

from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.llm.base import LLMAdapter
from magi.llm.provider_bridge import LLMProviderBridge
from magi.utils.model_context_messages import build_working_context_message

SYS = f"STABLE HEAD{SYSTEM_PROMPT_CACHE_BOUNDARY}"
WORKING_CONTEXT = build_working_context_message("MEMORY TAIL")
assert WORKING_CONTEXT is not None


class _AnthropicAdapter(LLMAdapter):
    def __init__(self, client: Any) -> None:
        self._client = client

    async def generate(self, prompt: str, max_tokens: Optional[int] = None,
                       temperature: float = 0.7, **kwargs) -> str:
        return "generated"

    async def generate_stream(self, prompt: str, max_tokens: Optional[int] = None,
                              temperature: float = 0.7, **kwargs) -> AsyncIterator[str]:
        if False:
            yield ""

    async def chat(self, messages: List[Dict[str, str]], max_tokens: Optional[int] = None,
                   temperature: float = 0.7, **kwargs) -> str:
        return "chat-ok"

    async def chat_stream(self, messages: List[Dict[str, str]], max_tokens: Optional[int] = None,
                          temperature: float = 0.7, **kwargs) -> AsyncIterator[str]:
        if False:
            yield ""

    @property
    def model_name(self) -> str:
        return "claude-opus-4-8"

    @property
    def provider_name(self) -> str:
        return "anthropic"

    @property
    def base_url(self) -> Optional[str]:
        return None


class _RecordingMessagesClient:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.kwargs: Dict[str, Any] = {}

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def _bridge(client: _RecordingMessagesClient) -> LLMProviderBridge:
    llm = _AnthropicAdapter(client=SimpleNamespace(messages=client))
    bridge = LLMProviderBridge(llm)
    bridge.is_anthropic = lambda: True  # type: ignore[method-assign]
    return bridge


def _text_response() -> Any:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text="ok")],
        usage=SimpleNamespace(input_tokens=1, output_tokens=1),
    )


@pytest.mark.asyncio
async def test_request_marks_stable_history_before_turn_context() -> None:
    client = _RecordingMessagesClient(_text_response())
    bridge = _bridge(client)

    await bridge.chat_response(
        system_prompt=SYS,
        messages=[
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            WORKING_CONTEXT,
            {"role": "user", "content": "u2"},
        ],
    )

    sent = client.kwargs["messages"]
    # The explicit Working Context is index 2, so the breakpoint lands on
    # the stable message immediately before it (a1, index 1).
    assert sent[1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    # The Working Context and current user turn are NOT breakpoints (volatile).
    assert "cache_control" not in str(sent[2:])
    # Older history before the boundary stays unmarked.
    assert "cache_control" not in str(sent[0])


@pytest.mark.asyncio
async def test_no_history_breakpoint_on_first_turn() -> None:
    client = _RecordingMessagesClient(_text_response())
    bridge = _bridge(client)

    await bridge.chat_response(
        system_prompt=SYS,
        messages=[
            WORKING_CONTEXT,
            {"role": "user", "content": "only turn"},
        ],
    )

    # No prior history to cache; the Working Context message must
    # not carry a breakpoint. System head marker lives in kwargs["system"], not here.
    assert "cache_control" not in str(client.kwargs["messages"])


@pytest.mark.asyncio
@pytest.mark.parametrize("with_boundary", [True, False])
@pytest.mark.parametrize("cache_system", [True, False])
async def test_native_system_cache_policy_preserves_head_and_one_hour_ttl(
    with_boundary, cache_system
):
    client = _RecordingMessagesClient(_text_response())
    bridge = _bridge(client)
    system = "STABLE SYSTEM" + (
        f"\n{SYSTEM_PROMPT_CACHE_BOUNDARY}\nVOLATILE TAIL" if with_boundary else ""
    )
    await bridge.chat_response(
        system_prompt=system,
        messages=[{"role": "user", "content": "hi"}],
        cache_system=cache_system,
    )
    expected = (
        [
            {
                "type": "text",
                "text": "STABLE SYSTEM",
                "cache_control": {"type": "ephemeral", "ttl": "1h"},
            }
        ]
        if with_boundary or cache_system
        else "STABLE SYSTEM"
    )
    assert client.kwargs["system"] == expected
    assert SYSTEM_PROMPT_CACHE_BOUNDARY not in str(client.kwargs)


@pytest.mark.asyncio
async def test_tool_loop_marks_pre_turn_history_and_tool_result_tail() -> None:
    client = _RecordingMessagesClient(_text_response())
    bridge = _bridge(client)

    # A completed prior turn, then the current human turn that kicked off a tool
    # loop (tool results are role "tool"). Two message breakpoints: the rolling
    # history boundary (a1, reused across turns) and the growing tool-result tail
    # (reused across iterations of THIS turn's loop). The mid-loop tool_use turn
    # is never a breakpoint.
    await bridge.chat_with_tools(
        system_prompt=SYS,
        messages=[
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            WORKING_CONTEXT,
            {"role": "user", "content": "u2"},
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "t1", "name": "bash", "input": {}}],
            },
            {"role": "tool", "tool_call_id": "t1", "content": '{"success": true}'},
        ],
        tools=[{"type": "function", "function": {"name": "bash"}}],
    )

    sent = client.kwargs["messages"]
    # rolling history boundary: the explicit context follows a1.
    assert sent[1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    # the mid-loop assistant tool_use turn is NOT a breakpoint.
    assert "cache_control" not in str(sent[4])
    # the tool-result tail IS a breakpoint (5m), so the next loop iteration hits.
    assert sent[5]["content"][-1]["cache_control"] == {"type": "ephemeral"}


@pytest.mark.asyncio
async def test_retrieval_intent_marks_only_the_static_system_prefix() -> None:
    from magi.memory.hybrid_retrieval.llm_intent import LLMIntentDecider, _LLM_SYSTEM_PROMPT
    from magi.memory.hybrid_retrieval.models import IntentDeciderInput

    response = _text_response()
    response.content[0].text = '{"query_mode":"summary"}'
    client = _RecordingMessagesClient(response)
    intent = LLMIntentDecider(_bridge(client))
    for query in ("What changed in our project?", "Compare last year and this year"):
        result = await intent.evaluate(IntentDeciderInput(query=query))
        assert result is not None
        (system_prefix,) = client.kwargs["system"]
        assert system_prefix["text"] == _LLM_SYSTEM_PROMPT
        assert system_prefix["cache_control"]["type"] == "ephemeral"
        assert "cache_control" not in str(client.kwargs["messages"])
        assert query in str(client.kwargs["messages"])
