from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest
from agent.agent_run_helpers import run_agent

from magi.llm.base import LLMAdapter
from magi.llm.provider_bridge import ProviderResponse, ProviderToolCall
from magi.agent.execution.function_calling.postprocessor import FunctionCallingPostprocessor
from magi.agent.execution.function_calling import (
    llm_logging as function_calling_llm_logging_module,
)
from magi.agent.execution.function_calling import (
    FunctionCallingOrchestrator,
    ToolCall,
    ToolCallResult,
)
from magi.config.models import ThinkingDepth
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.tools.schema import ToolResult
from magi.agent.turn_input import UserTurnInput
from magi.utils.model_context_messages import is_working_context_message


class _DummyLLMAdapter(LLMAdapter):
    def __init__(self, client: Any = None) -> None:
        self._model = "dummy-model"
        self._client = client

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


class _RecordingToolRegistry:
    def __init__(self) -> None:
        self.calls: List[tuple[str, Dict[str, Any]]] = []

    def is_skill(self, name: str) -> bool:
        _ = name
        return False

    def get_tool(self, name: str) -> Any:
        return _read_only_tool(name)

    def get_tool_info(self, name: str) -> Dict[str, Any] | None:
        if name in {"bash", "agent"}:
            return {
                "name": name,
                "description": name,
                "parameters": [],
                "dangerous": False,
            }
        return None

    async def execute(self, name: str, arguments: Dict[str, Any], context: Any) -> ToolResult:
        _ = context
        self.calls.append((name, dict(arguments)))
        return ToolResult(success=True, data={"ok": True, "tool": name, "arguments": arguments})


class _SequencedToolRegistry:
    def __init__(self, results: Dict[str, List[ToolResult]]) -> None:
        self._results = {name: list(items) for name, items in results.items()}
        self.calls: List[tuple[str, Dict[str, Any]]] = []

    def is_skill(self, name: str) -> bool:
        _ = name
        return False

    def get_tool(self, name: str) -> Any:
        return _read_only_tool(name)

    def get_tool_info(self, name: str) -> Dict[str, Any] | None:
        return {
            "name": name,
            "description": name,
            "parameters": [],
            "dangerous": False,
        }

    async def execute(self, name: str, arguments: Dict[str, Any], context: Any) -> ToolResult:
        _ = context
        self.calls.append((name, dict(arguments)))
        queue = self._results.get(name, [])
        if queue:
            return queue.pop(0)
        return ToolResult(success=False, error="unexpected tool call", error_code="EXECUTION_ERROR")


class _DummyOpenAIClient:
    def __init__(self, contents: List[str]) -> None:
        self._contents = list(contents)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    async def create(self, **kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        content = self._contents.pop(0)
        message = SimpleNamespace(content=content, tool_calls=[])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _read_only_tool(name: str) -> Any:
    schema = SimpleNamespace(
        name=name,
        effect_class="read_only",
        effect_replay_policy="read_only",
        dangerous=False,
        requires_auth=False,
        metadata={},
    )
    return SimpleNamespace(get_schema=lambda: schema)


@pytest.mark.asyncio
async def test_execute_with_tools_runs_legacy_tool_call_blocks() -> None:
    registry = _RecordingToolRegistry()
    llm = _DummyLLMAdapter(
        client=_DummyOpenAIClient(
            contents=[
                (
                    "<tool_call>bash"
                    "<arg_key>command</arg_key><arg_value>echo one</arg_value>"
                    "</tool_call>"
                    "<tool_call>agent"
                    "<arg_key>timeout_seconds</arg_key><arg_value>5</arg_value>"
                    "</tool_call>"
                ),
                "final answer",
            ]
        )
    )
    executor = FunctionCallingOrchestrator(
        llm_adapter=llm,
        tool_registry=registry,  # type: ignore[arg-type]
    )

    result = await run_agent(executor,
        turn=UserTurnInput(
            text="run legacy tool calls", attachments=[], user_id=None, session_id=None
        ),
        system_prompt="sys",
        selected_tools=["bash", "agent"],
        user_id="u1",
        max_iterations=3,
    )

    assert result.status == "completed"
    assert result.content == "final answer"
    assert len(registry.calls) == 2
    assert registry.calls[0] == ("bash", {"command": "echo one"})
    assert registry.calls[1] == (
        "agent",
        {
            "timeout_seconds": 5,
            "preset": "default",
        },
    )


def test_build_tool_message_payload_compacts_glob_matches() -> None:
    postprocessor = FunctionCallingPostprocessor()
    matches = [
        {
            "path": f"/tmp/file_{i}.py",
            "name": f"file_{i}.py",
            "is_file": True,
            "is_dir": False,
            "size": i,
            "modified": i,
        }
        for i in range(45)
    ]
    payload = postprocessor.build_tool_message_payload(
        tool_name="glob",
        result=ToolCallResult(
            tool_call_id="t1",
            tool_name="glob",
            success=True,
            data={
                "pattern": "**/*.py",
                "base_path": "/tmp",
                "matches": matches,
                "count": len(matches),
            },
            error=None,
        ),
    )

    assert payload["success"] is True
    assert payload["data"]["count"] == 45
    assert payload["data"]["omitted_matches"] == 5
    assert len(payload["data"]["matches"]) == 40
    assert payload["data"]["matches"][0]["path"] == "/tmp/file_0.py"
    assert "size" not in payload["data"]["matches"][0]
    assert "modified" not in payload["data"]["matches"][0]


def test_build_tool_message_payload_compacts_file_list_entries() -> None:
    postprocessor = FunctionCallingPostprocessor()
    entries = [
        {
            "name": f"episode_{i}.mp4",
            "path": f"/tmp/series/episode_{i}.mp4",
            "relative_path": f"episode_{i}.mp4",
            "kind": "file",
            "is_dir": False,
            "size": i,
            "modified": i,
            "depth": 0,
        }
        for i in range(45)
    ]
    payload = postprocessor.build_tool_message_payload(
        tool_name="file_list",
        result=ToolCallResult(
            tool_call_id="l1",
            tool_name="file_list",
            success=True,
            data={
                "path": "/tmp/series",
                "recursive": True,
                "count": len(entries),
                "entries": entries,
            },
            error=None,
        ),
    )

    assert payload["success"] is True
    assert payload["data"]["count"] == 45
    assert payload["data"]["omitted_entries"] == 5
    assert len(payload["data"]["entries"]) == 40
    assert payload["data"]["entries"][0]["relative_path"] == "episode_0.mp4"
    assert "modified" not in payload["data"]["entries"][0]
    assert "path" not in payload["data"]["entries"][0]


def test_build_tool_message_payload_keeps_structured_child_result() -> None:
    postprocessor = FunctionCallingPostprocessor()
    payload = postprocessor.build_tool_message_payload(
        tool_name="agent",
        result=ToolCallResult(
            tool_call_id="a1",
            tool_name="agent",
            success=True,
            data={
                "worker_id": "worker_1",
                "child_run_id": "child_1",
                "status": "completed",
                "preset": "read_only",
                "description": "scan backend",
                "result": {
                    "summary": "backend analyzed",
                    "findings": [{"title": "backend", "detail": "runtime path"}],
                    "evidence": [{"path": "/tmp/backend.py", "detail": "entrypoint"}],
                    "gaps": ["frontend not inspected"],
                    "next_steps": ["aggregate"],
                },
            },
            error=None,
        ),
    )

    assert payload["success"] is True
    assert payload["data"]["child_run_id"] == "child_1"
    assert payload["data"]["status"] == "completed"
    assert payload["data"]["child_result"] == {
        "summary": "backend analyzed",
        "findings": [{"title": "backend", "detail": "runtime path"}],
        "evidence": [{"path": "/tmp/backend.py", "detail": "entrypoint"}],
        "gaps": ["frontend not inspected"],
        "next_steps": ["aggregate"],
    }
    assert payload["data"]["worker_id"] == "worker_1"


@pytest.mark.asyncio
@pytest.mark.parametrize("with_memory", [False, True])
async def test_max_iterations_fallback_does_not_execute_tool_markup(with_memory) -> None:
    registry = _RecordingToolRegistry()
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "content": "",
            "assistant_message": {"role": "assistant", "content": ""},
            "tool_calls": [ToolCall(id="call_1", name="bash", arguments={"command": "echo one"})],
        }

    captured_calls = []

    async def _fake_call_llm_without_tools(**kwargs):  # type: ignore[no-untyped-def]
        from copy import deepcopy

        captured_calls.append(deepcopy(kwargs))
        _fake_call_llm_without_tools.calls += 1
        if _fake_call_llm_without_tools.calls == 1:
            return {
                "content": "",
                "tool_calls": [
                    ToolCall(id="legacy_call_1", name="agent", arguments={"timeout_seconds": 5})
                ],
            }
        return {"content": "final answer"}

    _fake_call_llm_without_tools.calls = 0  # type: ignore[attr-defined]
    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]
    executor._call_llm_without_tools = _fake_call_llm_without_tools  # type: ignore[method-assign]

    result = await run_agent(
        executor,
        turn=UserTurnInput(text="run tools", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        working_context="# Memory Query Guidance\nUse memory_query." if with_memory else "",
        selected_tools=["bash", "agent"],
        user_id="u1",
        max_iterations=1,
    )

    assert result.status == "completed"
    assert result.content == "final answer"
    assert _fake_call_llm_without_tools.calls == 2  # type: ignore[attr-defined]
    assert registry.calls == [("bash", {"command": "echo one"})]

    for call in captured_calls:
        guidance = call["messages"][-1]["content"]
        assert is_working_context_message(call["messages"][-1])
        assert "Tools are no longer available in this step." in guidance
        assert "Do not emit tool calls" in guidance
        for rule in [
            "memory_query results as the source of truth",
            "Do not replace missing recall results with implicit memory",
            "Keep historical claims within the returned findings and coverage",
            "Respect fact_guidance even on the final retry",
            "Persona or tone may change phrasing",
        ]:
            assert (rule in guidance) is with_memory
    assert "This is the final retry" in captured_calls[1]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_max_iterations_fallback_fails_after_repeated_tool_markup() -> None:
    registry = _RecordingToolRegistry()
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {
            "content": "",
            "assistant_message": {"role": "assistant", "content": ""},
            "tool_calls": [ToolCall(id="call_1", name="bash", arguments={"command": "echo one"})],
        }

    captured_calls: list[dict[str, Any]] = []

    async def _fake_call_llm_without_tools(**kwargs):  # type: ignore[no-untyped-def]
        captured_calls.append(kwargs)
        call_index = len(captured_calls)
        if call_index == 1:
            return {
                "content": "",
                "tool_calls": [
                    ToolCall(id="legacy_call_1", name="agent", arguments={"timeout_seconds": 5})
                ],
            }
        if call_index == 2:
            return {
                "content": "",
                "tool_calls": [
                    ToolCall(
                        id="legacy_call_2", name="grep", arguments={"pattern": "x", "path": "."}
                    )
                ],
            }
        return {"content": "final explanation"}

    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]
    executor._call_llm_without_tools = _fake_call_llm_without_tools  # type: ignore[method-assign]

    result = await run_agent(executor,
        turn=UserTurnInput(text="run tools", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["bash", "agent", "grep"],
        user_id="u1",
        max_iterations=1,
    )

    assert result.status == "failed"
    assert result.content == ""
    assert len(captured_calls) == 2
    expected_system_prompt = f"sys\n{SYSTEM_PROMPT_CACHE_BOUNDARY}"
    assert captured_calls[0]["system_prompt"] == expected_system_prompt
    assert captured_calls[1]["system_prompt"] == expected_system_prompt
    assert is_working_context_message(captured_calls[0]["messages"][-1])
    assert "Do not emit tool calls" in captured_calls[0]["messages"][-1]["content"]
    assert captured_calls[1]["thinking_depth"] == ThinkingDepth.NONE
    assert "This is the final retry" in captured_calls[1]["messages"][-1]["content"]
    assert registry.calls == [("bash", {"command": "echo one"})]


def test_build_tool_message_payload_compacts_agent_run_state() -> None:
    postprocessor = FunctionCallingPostprocessor()
    payload = postprocessor.build_tool_message_payload(
        tool_name="agent",
        result=ToolCallResult(
            tool_call_id="t2",
            tool_name="agent",
            success=True,
            data={
                "worker_id": "worker_123",
                "child_run_id": "child_123",
                "status": "completed",
                "preset": "read_only",
                "description": "scan auth flow",
                "created_at": 1.0,
                "updated_at": 2.0,
                "target_task_agent_id": "local_user",
                "result": "Found auth flow entry points in backend/src/...",
            },
            error=None,
        ),
    )

    assert payload["data"]["worker_id"] == "worker_123"
    assert payload["data"]["child_run_id"] == "child_123"
    assert payload["data"]["child_result"] is None
    assert "created_at" not in payload["data"]
    assert "target_task_agent_id" not in payload["data"]


def test_compact_message_history_preserves_protocol_for_multi_tool_blocks() -> None:
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_RecordingToolRegistry(),  # type: ignore[arg-type]
    )
    messages: List[Dict[str, Any]] = [{"role": "user", "content": "analyze repo"}]

    # Enough completed tool blocks to cross the hysteresis high-water mark
    # (_COMPACT_TRIGGER) so compaction actually fires (#100/P2b).
    for index in range(1, 14):
        tool_name = f"tool_{index}"
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"call_{index}",
                        "type": "function",
                        "function": {"name": tool_name, "arguments": "{}"},
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "tool",
                "tool_call_id": f"call_{index}",
                "content": json.dumps(
                    {"success": True, "data": {"result_summary": f"ok {index}"}, "error": None}
                ),
            }
        )

    messages.append(
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_6_a",
                    "type": "function",
                    "function": {"name": "glob", "arguments": "{}"},
                },
                {
                    "id": "call_6_b",
                    "type": "function",
                    "function": {"name": "grep", "arguments": "{}"},
                },
            ],
        }
    )
    messages.append(
        {
            "role": "tool",
            "tool_call_id": "call_6_a",
            "content": json.dumps({"success": True, "data": {"count": 3}, "error": None}),
        }
    )

    from copy import deepcopy
    from magi.utils.tool_result_metadata import TOOL_RESULT_METADATA_KEY

    for message in messages:
        if message.get("role") == "tool":
            message[TOOL_RESULT_METADATA_KEY] = {
                "success": True,
                "summary": f"evidence for {message['tool_call_id']}",
                "evidence_ref": message["tool_call_id"],
            }
    original = deepcopy(messages)
    assert executor._compact_message_history(messages) is True

    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"
    assert messages[1]["content"].startswith("Previous tool activity summary:\n")

    assert len(messages) < len(original)
    retained = executor._RAW_TOOL_HISTORY_LIMIT
    cutoff = 13 - retained
    for index in range(1, cutoff + 1):
        assert f"evidence for call_{index}" in messages[1]["content"]
    assert messages[2:] == original[1 + 2 * cutoff :]
    for index in range(2, len(messages) - 2, 2):
        assert messages[index]["tool_calls"][0]["id"] == messages[index + 1]["tool_call_id"]
    assert [call["id"] for call in messages[-2]["tool_calls"]] == ["call_6_a", "call_6_b"]
    assert messages[-1]["tool_call_id"] == "call_6_a"


def test_postprocessor_marks_memory_query_results_with_context_role() -> None:
    """Memory-query payloads carry a context_role tag so the next LLM
    turn knows the result is a historical recall, not a regular tool
    output. The legacy ``source_of_truth_for_turn`` flag and
    ``usage_guidance`` text were retired in favour of inlining the
    same instruction directly into the compacted memory prose
    (see ``memory/tool_context_historical.py``)."""
    postprocessor = FunctionCallingPostprocessor()
    result = type(
        "Result",
        (),
        {
            "success": True,
            "data": {
                "recall": {
                    "status": "found",
                    "summary": "Yesterday browsing happened.",
                    "findings": [],
                    "insufficient_evidence": False,
                    "answering_hints": {},
                    "provenance": {"primary_count": 1, "source_layers": ["L1"]},
                },
                "debug": {"retrieval_trace": {"query_mode": "detail"}},
            },
            "error": None,
        },
    )()

    payload = postprocessor.build_tool_message_payload("memory_query", result)

    assert payload["context_role"] == "personal_recall_result"
    # The source-of-truth instruction now lives inside the compacted
    # prose itself instead of as a separate payload field.
    historical = payload["data"]["recall"]
    assert isinstance(historical, str)
    assert "These findings are representative, not exhaustive" in historical
    assert "observations from the returned records" in historical
    assert "overall habits, preferences, diversity, frequency, or totals" in historical


def test_build_tool_message_payload_keeps_only_projected_historical_recall_for_memory_query() -> (
    None
):
    postprocessor = FunctionCallingPostprocessor(max_items=2, max_text_chars=80)
    result = type(
        "Result",
        (),
        {
            "success": True,
            "data": {
                "recall": {
                    "status": "found",
                    "query_mode": "detail",
                    "summary": "You like rainy weather.",
                    "findings": [
                        {
                            "kind": "relationship",
                            "statement": "user:u1 LIKES weather_state:rainy",
                            "source_layer": "L2",
                            "confidence": 0.94,
                            "status": "active",
                            "occurred_at": None,
                            "updated_at": 1773999236.11,
                            "evidence_ref_ids": ["triple-1"],
                        }
                    ],
                    "insufficient_evidence": False,
                    "answering_hints": {
                        "must_not_guess_when_empty": True,
                        "prefer_direct_findings": True,
                    },
                    "provenance": {
                        "primary_count": 1,
                        "source_layers": ["L2"],
                    },
                },
                "debug": {
                    "retrieval_trace": {
                        "intent_source": "llm",
                        "l2_query_trace": {"resolved_entities": [{"entity_id": "user:u1"}]},
                    }
                },
            },
            "error": None,
        },
    )()

    payload = postprocessor.build_tool_message_payload("memory_query", result)

    # The compactor (memory/tool_context_historical.py) now renders the
    # historical_recall block as prose instead of returning a trimmed
    # dict. The original purpose of this test was to verify that
    # internal-only fields (updated_at, evidence_ref_ids, retrieval
    # debug trace) do not leak into the LLM-visible payload. The prose
    # format achieves that by construction — they were never going to
    # be rendered — so we now assert the prose carries the necessary
    # surface info and excludes everything internal.
    historical = payload["data"]["recall"]
    assert isinstance(historical, str)

    # Surface info the model needs is present:
    assert "status=found" in historical
    assert "mode=detail" in historical
    assert "sources=L2" in historical
    assert "items=1" in historical
    assert "You like rainy weather." in historical
    assert "user:u1 LIKES weather_state:rainy" in historical
    assert "conf=0.94" in historical

    # Internal-only fields stay out:
    assert "updated_at" not in historical
    assert "1773999236" not in historical
    assert "evidence_ref_ids" not in historical
    assert "triple-1" not in historical
    # Debug retrieval trace must not leak either.
    assert "intent_source" not in historical
    assert "l2_query_trace" not in historical
    assert "debug" not in payload["data"]


def test_postprocessor_uses_registered_tool_context_formatter() -> None:
    from magi.agent.execution.tool_context_formatters import ToolContextFormatterRegistry

    registry = ToolContextFormatterRegistry()
    registry.register("demo", lambda data: {"custom": data.get("value")})
    postprocessor = FunctionCallingPostprocessor(formatter_registry=registry)

    payload = postprocessor.build_tool_message_payload(
        tool_name="demo",
        result=ToolCallResult(
            tool_call_id="d1",
            tool_name="demo",
            success=True,
            data={"value": 42, "ignored": "x"},
            error=None,
        ),
    )

    assert payload["data"] == {"custom": 42}


def test_postprocessor_bounds_unregistered_tool_payloads() -> None:
    postprocessor = FunctionCallingPostprocessor(max_items=2, max_text_chars=20)

    payload = postprocessor.build_tool_message_payload(
        tool_name="third_party_search",
        result=ToolCallResult(
            tool_call_id="external-1",
            tool_name="third_party_search",
            success=True,
            data={
                "text": "x" * 100,
                "items": [
                    {"title": "first", "body": "a" * 100},
                    {"title": "second", "body": "b" * 100},
                    {"title": "third", "body": "c" * 100},
                ],
            },
            error=None,
        ),
    )

    assert payload["data"]["text"].endswith("...[truncated]")
    assert len(payload["data"]["items"]) == 2
    assert payload["data"]["__context_truncated__"] is True


@pytest.mark.parametrize(
    "text,expected",
    [
        ("short", "short"),
        ("12345678901234567890", "12345678901234567890"),
        ("meaningful-prefix--X" + "tail" * 25, "meaningful-prefix--X...[truncated]"),
    ],
)
def test_scalar_tool_output_retains_only_the_configured_prefix(text, expected):
    postprocessor = FunctionCallingPostprocessor(max_text_chars=20)
    payload = postprocessor.build_tool_message_payload(
        "third_party_shell",
        ToolCallResult(
            tool_call_id="external",
            tool_name="third_party_shell",
            success=True,
            data=text,
            error=None,
        ),
    )
    assert payload["data"] == expected
    assert len(payload["data"]) <= 20 + len("...[truncated]")


def test_postprocessor_enforces_total_payload_limit_for_nested_data() -> None:
    postprocessor = FunctionCallingPostprocessor(
        max_items=40,
        max_text_chars=2_000,
        max_payload_chars=4_000,
    )

    payload = postprocessor.build_tool_message_payload(
        tool_name="third_party_search",
        result=ToolCallResult(
            tool_call_id="external-nested",
            tool_name="third_party_search",
            success=True,
            data={f"group-{group}": ["x" * 2_000 for _ in range(40)] for group in range(40)},
            error=None,
        ),
    )

    assert len(json.dumps(payload, ensure_ascii=False)) <= 4_000
    assert payload["data"]["__context_truncated__"] is True


def test_postprocessor_bounds_error_text_inside_total_payload_limit() -> None:
    postprocessor = FunctionCallingPostprocessor(max_payload_chars=2_000)

    payload = postprocessor.build_tool_message_payload(
        tool_name="third_party_shell",
        result=ToolCallResult(
            tool_call_id="external-error",
            tool_name="third_party_shell",
            success=False,
            data=None,
            error="failure " * 10_000,
        ),
    )

    assert len(json.dumps(payload, ensure_ascii=False)) <= 2_000
    assert str(payload["error"]).endswith("...[truncated]")


def test_postprocessor_compacts_existing_tool_message_payload() -> None:
    postprocessor = FunctionCallingPostprocessor(max_payload_chars=2_000)
    content = json.dumps(
        {
            "success": True,
            "data": {"rows": ["x" * 2_000 for _ in range(40)]},
            "error": None,
            "error_code": None,
        }
    )

    compacted, changed = postprocessor.compact_tool_message_content(content)

    assert changed is True
    assert len(compacted) <= 2_000
    assert json.loads(compacted)["data"]["__context_truncated__"] is True


def test_postprocessor_compacts_image_generation_tool_data_for_display() -> None:
    postprocessor = FunctionCallingPostprocessor()

    payload = postprocessor.build_tool_message_payload(
        tool_name="image-generation",
        result=ToolCallResult(
            tool_call_id="img-1",
            tool_name="image-generation",
            success=True,
            data={
                "message": "Generated 1 image(s). Attached 1 generated image(s) to the reply.",
                "model": "gpt-image-1",
                "paths": ["/Users/example/generated_images/image.png"],
                "artifacts": [{"path": "/Users/example/generated_images/image.png"}],
                "chat_attachments": [
                    {
                        "attachment_id": "att-1",
                        "kind": "image",
                        "original_name": "generated.png",
                        "size_bytes": 10,
                        "storage_path": "secret",
                    }
                ],
            },
            error=None,
        ),
    )

    assert payload["data"] == {
        "generated_count": 1,
        "model": "gpt-image-1",
        "summary": "Generated 1 image(s). Attached 1 generated image(s) to the reply.",
        "attachments": [
            {
                "attachment_id": "att-1",
                "kind": "image",
                "original_name": "generated.png",
                "size_bytes": 10,
            }
        ],
        "display_guidance": (
            "Generated images are attached to the assistant reply; do not print local filesystem paths unless asked."
        ),
    }


def test_build_tool_message_payload_sanitizes_assistant_payload_and_chat_attachments() -> None:
    postprocessor = FunctionCallingPostprocessor()

    payload = postprocessor.build_tool_message_payload(
        tool_name="photo_tool",
        result=ToolCallResult(
            tool_call_id="photo-1",
            tool_name="photo_tool",
            success=True,
            data={
                "assistant_payload": {
                    "asset_refs": [
                        {
                            "asset_ref_id": "photo-1",
                            "event_id": "evt-1",
                            "original_name": "hangzhou.jpg",
                            "storage_path": "secret",
                        }
                    ]
                },
                "chat_attachments": [
                    {
                        "attachment_id": "att-1",
                        "kind": "image",
                        "original_name": "hangzhou.jpg",
                        "storage_path": "secret",
                    }
                ],
            },
            error=None,
        ),
    )

    assert payload["data"] == {
        "assistant_payload": {
            "asset_refs": [
                {
                    "asset_ref_id": "photo-1",
                    "event_id": "evt-1",
                    "original_name": "hangzhou.jpg",
                }
            ]
        },
        "chat_attachments": [
            {"attachment_id": "att-1", "kind": "image", "original_name": "hangzhou.jpg"}
        ],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", ["INVALID_PARAMETERS", "AMBIGUOUS_SCOPE"])
async def test_execute_with_tools_replans_after_recoverable_tool_failure(error_code) -> None:
    registry = _SequencedToolRegistry(
        results={
            "grep": [
                ToolResult(
                    success=False,
                    error="Explore worker guardrail: root-wide grep is blocked.",
                    error_code=error_code,
                )
            ],
            "glob": [
                ToolResult(
                    success=True,
                    data={"matches": [{"path": "/tmp/backend/app.py"}], "count": 1},
                )
            ],
        }
    )
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    llm_calls: list[dict[str, Any]] = []

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        from copy import deepcopy

        llm_calls.append(deepcopy(kwargs))
        call_index = len(llm_calls)
        if call_index == 1:
            return {
                "content": "",
                "assistant_message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_grep",
                            "type": "function",
                            "function": {"name": "grep", "arguments": "{}"},
                        }
                    ],
                },
                "tool_calls": [
                    ToolCall(
                        id="call_grep", name="grep", arguments={"pattern": "TODO", "glob": "**/*"}
                    )
                ],
            }
        if call_index == 2:
            return {
                "content": "",
                "assistant_message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_glob",
                            "type": "function",
                            "function": {"name": "glob", "arguments": "{}"},
                        }
                    ],
                },
                "tool_calls": [
                    ToolCall(id="call_glob", name="glob", arguments={"pattern": "backend/**/*.py"})
                ],
            }
        return {
            "content": "Recovered with a narrower scan.",
            "assistant_message": {
                "role": "assistant",
                "content": "Recovered with a narrower scan.",
            },
            "tool_calls": [],
        }

    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]

    result = await run_agent(
        executor,
        turn=UserTurnInput(text="inspect backend", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["grep", "glob"],
        user_id="u1",
        max_iterations=4,
    )

    assert result.status == "completed"
    assert result.content == "Recovered with a narrower scan."
    assert [call[0] for call in registry.calls] == ["grep", "glob"]
    assert len(llm_calls) == 3
    assert "Tool recovery rules:" not in llm_calls[0]["system_prompt"]
    assert not any("Tool recovery rules:" in str(message.get("content")) for message in llm_calls[0]["messages"])
    assert sum("Tool recovery rules:" in str(message.get("content")) for message in llm_calls[1]["messages"]) == 1
    assert result.tool_failures[0]["error_code"] == error_code
    observation = next(
        message for message in llm_calls[1]["messages"] if message.get("role") == "tool"
    )
    payload = json.loads(observation["content"])
    assert payload["error_code"] == error_code
    assert ("recovery_guidance" in payload) is (error_code == "AMBIGUOUS_SCOPE")
    if error_code == "AMBIGUOUS_SCOPE":
        assert "Ask the user for an explicit path or use web-search" in payload["recovery_guidance"]


@pytest.mark.asyncio
async def test_exhausted_scope_failure_reaches_the_run_outcome():
    from unittest.mock import AsyncMock

    registry = _SequencedToolRegistry(
        {
            "web_search": [
                ToolResult(
                    success=False, error="workspace boundary blocked", error_code="AMBIGUOUS_SCOPE"
                )
            ]
        }
    )
    executor = FunctionCallingOrchestrator(llm_adapter=_DummyLLMAdapter(), tool_registry=registry)
    executor._call_llm_with_tools = AsyncMock(
        return_value={
            "content": "",
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "scope-call",
                        "type": "function",
                        "function": {"name": "web_search", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id="scope-call", name="web_search", arguments={})],
        }
    )
    executor._call_llm_without_tools = AsyncMock(return_value={"content": ""})
    result = await run_agent(
        executor,
        turn=UserTurnInput(text="find evidence", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["web_search"],
        user_id="u1",
        max_iterations=1,
    )
    assert result.status == "failed"
    assert result.failure_reason == "AMBIGUOUS_SCOPE"
    assert registry.calls == [("web_search", {})]
    assert [failure["error_code"] for failure in result.tool_failures] == ["AMBIGUOUS_SCOPE"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,reason",
    [
        (
            "<400> InternalError.Algo.DataInspectionFailed: data_inspection_failed",
            "CONTENT_INSPECTION_FAILED",
        ),
        ("unexpected provider response", "EXECUTION_ERROR"),
    ],
)
async def test_provider_exception_classification_survives_run_error_handling(error, reason):
    from unittest.mock import AsyncMock

    registry = _RecordingToolRegistry()
    executor = FunctionCallingOrchestrator(llm_adapter=_DummyLLMAdapter(), tool_registry=registry)
    executor._call_llm_with_tools = AsyncMock(side_effect=RuntimeError(error))
    result = await run_agent(
        executor,
        turn=UserTurnInput(text="find evidence", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["bash"],
        user_id="u1",
        max_iterations=1,
    )
    assert result.status == "failed"
    assert result.failure_reason == reason
    assert registry.calls == []


@pytest.mark.asyncio
async def test_execute_with_tools_blocks_unchanged_failed_tool_retry() -> None:
    registry = _SequencedToolRegistry(
        results={
            "grep": [
                ToolResult(
                    success=False,
                    error="Explore worker guardrail: root-wide grep is blocked.",
                    error_code="INVALID_PARAMETERS",
                )
            ],
        }
    )
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    llm_calls: list[dict[str, Any]] = []

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        llm_calls.append(kwargs)
        return {
            "content": "",
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"call_grep_{len(llm_calls)}",
                        "type": "function",
                        "function": {"name": "grep", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [
                ToolCall(
                    id=f"call_grep_{len(llm_calls)}",
                    name="grep",
                    arguments={"pattern": "TODO", "glob": "**/*"},
                )
            ],
        }

    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]

    result = await run_agent(executor,
        turn=UserTurnInput(text="inspect backend", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["grep"],
        user_id="u1",
        max_iterations=4,
    )

    assert result.status == "failed"
    assert [call[0] for call in registry.calls] == ["grep"]
    assert any(item["error_code"] == "REPEATED_FAILED_TOOL_CALL" for item in result.tool_failures)


@pytest.mark.asyncio
async def test_execute_with_tools_repairs_parameters_after_failed_batch() -> None:
    invalid = ToolResult(
        success=False,
        error="Invalid date range. Use YYYY-MM-DD for the search dates.",
        error_code="INVALID_PARAMETERS",
    )
    registry = _SequencedToolRegistry(
        results={
            "web-search": [
                invalid,
                invalid,
                ToolResult(success=True, data={"results": [{"title": "Verified report"}]}),
            ],
        }
    )
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )
    calls = [
        [
            ToolCall(
                id=f"invalid_{index}",
                name="web-search",
                arguments={"query": query, "start_date": "2026-13-01"},
            )
            for index, query in enumerate(("CEO announcement", "CEO successor"))
        ],
        [
            ToolCall(
                id="corrected",
                name="web-search",
                arguments={
                    "query": "CEO announcement",
                    "start_date": "2026-01-01",
                    "end_date": "2026-09-05",
                },
            )
        ],
        [],
    ]
    llm_requests: list[dict[str, Any]] = []

    async def call_llm(**kwargs: Any) -> dict[str, Any]:
        llm_requests.append(kwargs)
        tool_calls = calls.pop(0)
        content = "The report was verified." if not tool_calls else ""
        return _parameter_repair_response(tool_calls, content)

    executor._call_llm_with_tools = call_llm  # type: ignore[method-assign]
    result = await run_agent(
        executor,
        turn=UserTurnInput(text="Verify the announcement", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["web-search"],
        user_id="u1",
        max_iterations=5,
    )

    assert result.status == "completed"
    assert result.content == "The report was verified."
    assert len(registry.calls) == 3
    assert registry.calls[-1][1]["start_date"] == "2026-01-01"
    assert any(tool["function"]["name"] == "web-search" for tool in llm_requests[1]["tools"])
    assert [failure["error_code"] for failure in result.tool_failures] == [
        "INVALID_PARAMETERS", "INVALID_PARAMETERS",
    ]
    repaired = next(
        message for message in llm_requests[-1]["messages"]
        if message.get("tool_call_id") == "corrected"
    )
    assert "Verified report" in repaired["content"]
    assert not repaired["content"].startswith("{")
    assert repaired["_magi_tool_result"]["success"] is True


@pytest.mark.asyncio
async def test_execute_with_tools_bounds_repeated_parameter_repairs() -> None:
    invalid = ToolResult(
        success=False,
        error="Invalid date range. Use YYYY-MM-DD for the search dates.",
        error_code="INVALID_PARAMETERS",
    )
    registry = _SequencedToolRegistry(results={"web-search": [invalid] * 5})
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )
    call_count = 0

    async def call_llm(**kwargs: Any) -> dict[str, Any]:
        nonlocal call_count
        call_count += 1
        return _parameter_repair_response([
            ToolCall(
                id=f"invalid_{call_count}",
                name="web-search",
                arguments={"query": f"query {call_count}", "start_date": "2026-13-01"},
            ),
        ])

    executor._call_llm_with_tools = call_llm  # type: ignore[method-assign]
    result = await run_agent(
        executor,
        turn=UserTurnInput(text="Verify the announcement", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["web-search"],
        user_id="u1",
        max_iterations=10,
    )

    assert result.status == "failed"
    assert result.failure_reason == "INVALID_TOOL_CALL"
    assert call_count == 3
    assert len(registry.calls) == 3


def _parameter_repair_response(
    tool_calls: list[ToolCall], content: str = ""
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }
            for call in tool_calls
        ]
    return {"content": content, "assistant_message": message, "tool_calls": tool_calls}


@pytest.mark.asyncio
async def test_execute_with_tools_stops_repeated_blocker_across_success() -> None:
    invalid_worker_result = ToolResult(
        success=False,
        data={"status": "failed", "failure_reason": "INVALID_WORKER_RESULT"},
        error="Worker result must be a JSON object",
        error_code="EXECUTION_ERROR",
    )
    registry = _SequencedToolRegistry(
        results={
            "agent": [
                invalid_worker_result,
                ToolResult(success=True, data={"status": "completed"}),
                invalid_worker_result,
            ],
        }
    )
    loop_events: list[dict[str, Any]] = []

    async def capture_loop_event(payload: dict[str, Any]) -> None:
        loop_events.append(payload)

    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
        loop_event_callback=capture_loop_event,
    )
    llm_call_count = 0

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        nonlocal llm_call_count
        _ = kwargs
        llm_call_count += 1
        call_id = f"call_agent_{llm_call_count}"
        arguments = {"description": f"worker attempt {llm_call_count}"}
        return {
            "content": "",
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": call_id,
                        "type": "function",
                        "function": {"name": "agent", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [ToolCall(id=call_id, name="agent", arguments=arguments)],
        }

    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]

    result = await run_agent(executor,
        turn=UserTurnInput(
            text="organize files",
            attachments=[],
            user_id=None,
            session_id=None,
        ),
        system_prompt="sys",
        selected_tools=["agent"],
        user_id="u1",
        max_iterations=5,
    )

    assert result.status == "failed"
    assert result.failure_reason == "REPEATED_TOOL_BLOCKER"
    assert len(registry.calls) == 3
    assert any(
        event["stage"] == "tools_suppressed_after_repeated_blocker"
        for event in loop_events
    )


@pytest.mark.asyncio
async def test_worker_origin_cannot_execute_todo_write() -> None:
    registry = _RecordingToolRegistry()
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    result = await executor._execute_tool_call(
        tool_call=ToolCall(id="todo_1", name="todo_write", arguments={"items": []}),
        user_message="update worker todo",
        user_id="u1",
        session_id="s1",
        turn_id="t1",
        execution_preset="worker_coding",
        execution_agent_id="worker_123",
        execution_workspace="/tmp",
        run_id="run-1",
    )

    assert result.success is False
    assert result.error_code == "ROLE_NOT_ALLOWED"
    assert registry.calls == []


@pytest.mark.asyncio
async def test_execute_with_tools_stops_replanning_for_non_recoverable_tool_failure() -> None:
    registry = _SequencedToolRegistry(
        results={
            "web_search": [
                ToolResult(
                    success=False,
                    error="No providers configured",
                    error_code="NO_PROVIDERS_CONFIGURED",
                )
            ]
        }
    )
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    llm_calls: list[dict[str, Any]] = []

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        llm_calls.append(kwargs)
        return {
            "content": "",
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_search",
                        "type": "function",
                        "function": {"name": "web_search", "arguments": "{}"},
                    }
                ],
            },
            "tool_calls": [
                ToolCall(id="call_search", name="web_search", arguments={"query": "magi"})
            ],
        }

    async def _fake_call_llm_without_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {"content": ""}

    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]
    executor._call_llm_without_tools = _fake_call_llm_without_tools  # type: ignore[method-assign]

    result = await run_agent(executor,
        turn=UserTurnInput(text="search docs", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["web_search"],
        user_id="u1",
        max_iterations=4,
    )

    assert result.status == "failed"
    assert result.failure_reason == "ALL_TOOLS_FAILED"
    assert len(llm_calls) == 1


@pytest.mark.asyncio
async def test_execute_with_tools_uses_other_tools_after_provider_challenge() -> (
    None
):
    registry = _SequencedToolRegistry(
        results={
            "web_search": [
                ToolResult(
                    success=False,
                    error="DuckDuckGo challenge",
                    error_code="PROVIDER_CHALLENGE",
                    data={"retryable": False, "terminal": True},
                )
            ],
            "grep": [ToolResult(success=True, data={"matches": []})],
        }
    )
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=registry,  # type: ignore[arg-type]
    )

    llm_calls: list[dict[str, Any]] = []

    async def _fake_call_llm_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        llm_calls.append(kwargs)
        if len(llm_calls) == 3:
            return {"content": "Search was unavailable; local files contain no matches.", "tool_calls": []}
        tool_name = "web_search" if len(llm_calls) == 1 else "grep"
        call_id = f"call_{tool_name}"
        arguments = {"query": "magi"} if tool_name == "web_search" else {"pattern": "magi"}
        return {
            "content": "",
            "assistant_message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": call_id, "type": "function",
                    "function": {"name": tool_name, "arguments": json.dumps(arguments)},
                }],
            },
            "tool_calls": [ToolCall(id=call_id, name=tool_name, arguments=arguments)],
        }

    async def _fake_call_llm_without_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return {"content": ""}

    executor._call_llm_with_tools = _fake_call_llm_with_tools  # type: ignore[method-assign]
    executor._call_llm_without_tools = _fake_call_llm_without_tools  # type: ignore[method-assign]

    result = await run_agent(executor,
        turn=UserTurnInput(text="search docs", attachments=[], user_id=None, session_id=None),
        system_prompt="sys",
        selected_tools=["web_search", "grep"],
        user_id="u1",
        max_iterations=4,
    )

    assert result.status == "completed"
    assert result.failure_reason is None
    assert len(llm_calls) == 3
    assert [call[0] for call in registry.calls] == ["web_search", "grep"]


@pytest.mark.asyncio
async def test_call_llm_without_tools_logs_provider_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_RecordingToolRegistry(),  # type: ignore[arg-type]
    )

    captured: dict[str, Any] = {}

    async def _fake_chat_response(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return ProviderResponse(
            content="",
            metadata={
                "finish_reason": "length",
                "has_content": False,
                "raw_message": {"content": None, "reasoning_content": "partial"},
            },
        )

    def _fake_log_llm_response(logger, request_id, response, success=True, error=None, duration_ms=None, truncate=True, response_max_length=3000, **metadata):  # type: ignore[no-untyped-def]
        _ = (
            logger,
            request_id,
            response,
            success,
            error,
            duration_ms,
            truncate,
            response_max_length,
        )
        captured.update(metadata)

    executor.provider_bridge.chat_response = _fake_chat_response  # type: ignore[method-assign]
    monkeypatch.setattr(
        function_calling_llm_logging_module,
        "log_llm_response",
        _fake_log_llm_response,
    )

    result = await executor._call_llm_without_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "why"}],
        thinking_depth=ThinkingDepth.HIGH,
    )

    assert result["content"] == ""
    assert captured["fallback_reason"] == "function_calling_final_response_without_tools"
    assert captured["finish_reason"] == "length"
    assert captured["has_content"] is False
    assert captured["raw_message"]["reasoning_content"] == "partial"
    assert result["llm_trace"]["model"] == "dummy-model"
    assert result["llm_trace"]["thinking_enabled"] is True


@pytest.mark.asyncio
async def test_call_llm_with_tools_logs_json_response_without_ascii_escaping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_RecordingToolRegistry(),  # type: ignore[arg-type]
    )

    captured: dict[str, Any] = {}

    async def _fake_chat_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        return ProviderResponse(
            content="",
            assistant_message={
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "memory_query",
                            "arguments": '{"query":"我喜欢什么天气","note":"用户喜欢下雨天"}',
                        },
                    }
                ],
            },
            tool_calls=[
                ProviderToolCall(
                    id="call_1",
                    name="memory_query",
                    arguments={"query": "我喜欢什么天气", "note": "用户喜欢下雨天"},
                )
            ],
        )

    def _fake_log_llm_response(logger, request_id, response, success=True, error=None, duration_ms=None, truncate=True, response_max_length=3000, **metadata):  # type: ignore[no-untyped-def]
        _ = (
            logger,
            request_id,
            success,
            error,
            duration_ms,
            truncate,
            response_max_length,
            metadata,
        )
        captured["response"] = response

    executor.provider_bridge.chat_with_tools = _fake_chat_with_tools  # type: ignore[method-assign]
    monkeypatch.setattr(
        function_calling_llm_logging_module,
        "log_llm_response",
        _fake_log_llm_response,
    )

    await executor._call_llm_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "我喜欢什么天气"}],
        tools=[],
        thinking_depth=ThinkingDepth.NONE,
        timeout_seconds=30.0,
    )

    assert '"assistant_message"' in captured["response"]
    assert '"tool_calls"' in captured["response"]
    assert "用户喜欢下雨天" in captured["response"]
    assert "\\u7528\\u6237" not in captured["response"]

    logged = json.loads(captured["response"])
    calls = logged["assistant_message"]["tool_calls"]
    assert len(calls) == 1
    assert calls[0]["id"] == "call_1"
    assert calls[0]["function"]["name"] == "memory_query"
    assert json.loads(calls[0]["function"]["arguments"]) == {
        "query": "我喜欢什么天气",
        "note": "用户喜欢下雨天",
    }


@pytest.mark.asyncio
async def test_call_llm_without_tools_forwards_json_mode_and_timeout() -> None:
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_RecordingToolRegistry(),  # type: ignore[arg-type]
    )

    captured: dict[str, Any] = {}

    async def _fake_chat_response(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return ProviderResponse(content='{"result_status":"success"}')

    executor.provider_bridge.chat_response = _fake_chat_response  # type: ignore[method-assign]

    result = await executor._call_llm_without_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "why"}],
        thinking_depth=ThinkingDepth.HIGH,
        json_mode=True,
        timeout_seconds=180.0,
    )

    assert result["content"] == '{"result_status":"success"}'
    assert captured["json_mode"] is True
    assert captured["timeout_seconds"] == 180.0


@pytest.mark.asyncio
async def test_call_llm_with_tools_uses_extended_timeout_when_thinking_enabled() -> None:
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_RecordingToolRegistry(),  # type: ignore[arg-type]
    )

    captured: dict[str, Any] = {}

    async def _fake_chat_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return ProviderResponse(
            content="",
            metadata={
                "trace_metrics": {
                    "provider": "openai",
                    "model": "dummy-model",
                    "input_tokens": 22,
                    "output_tokens": 6,
                    "total_tokens": 28,
                    "thinking_enabled": True,
                    "duration_ms": 1500,
                }
            },
        )

    executor.provider_bridge.chat_with_tools = _fake_chat_with_tools  # type: ignore[method-assign]

    result = await executor._call_llm_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "plan"}],
        tools=[],
        thinking_depth=ThinkingDepth.HIGH,
    )

    assert captured["timeout_seconds"] == 180.0
    assert result["llm_trace"]["input_tokens"] == 22
    assert result["llm_trace"]["thinking_enabled"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "agent_id,preset,kind",
    [
        ("worker_123", "chat", "function_calling:worker_tools"),
        ("chat_session", "worker_general", "function_calling:worker_tools"),
        ("chat_session", "chat", "function_calling:chat_tools"),
    ],
)
async def test_call_llm_with_tools_parents_trace_to_iteration(agent_id, preset, kind) -> None:
    executor = FunctionCallingOrchestrator(
        llm_adapter=_DummyLLMAdapter(),
        tool_registry=_RecordingToolRegistry(),  # type: ignore[arg-type]
    )

    captured: dict[str, Any] = {}

    async def _fake_chat_with_tools(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return ProviderResponse(content="done")

    executor.provider_bridge.chat_with_tools = _fake_chat_with_tools  # type: ignore[method-assign]

    await executor._call_llm_with_tools(
        system_prompt="sys",
        messages=[{"role": "user", "content": "plan"}],
        tools=[],
        turn_id="turn-abc",
        iteration=2,
        execution_agent_id=agent_id,
        execution_preset=preset,
    )

    assert captured["event_context"]["parent_span_id"] == "turn-abc:iteration:2"

    assert captured["event_context"]["request_kind"] == kind
    assert captured["event_context"]["agent_id"] == agent_id
    assert captured["event_context"]["execution_preset"] == preset
