"""Keep indexical anchors private and bound to real dialogue."""

from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, MagicMock

from _shared.capability_tools import invoke_tool
from magi.agent.execution.instructions import RunInstructions
from magi.core.tool_capabilities import ToolCapabilities
from magi.utils.model_context_messages import (
    build_launch_context_message,
    build_runtime_world_state_message,
    build_working_context_message,
)
from _shared.personal_retrieval import personal_port


def _make_fake_mq(fake_payload=None):
    """Build a minimal fake MemoryQueryPort."""
    if fake_payload is None:
        fake_payload = AsyncMock(
            l0_workbench=[], l1_events=[], l1_evidence_bundles=[],
            l1_timeline_summary=[], l2_entity_cards=[], l2_relationships=[],
            l2_assertions=[], l3_reflections=[], l4_procedures=[], trace={},
        )

    def _build_query(**kwargs):
        from magi.memory.hybrid_retrieval import build_query
        return build_query(**kwargs)

    def _project(**kwargs):
        from magi.memory.retrieval_projection import project_historical_recall
        return project_historical_recall(**kwargs)

    mq = MagicMock(name="memory_query_port")
    mq.build_query.side_effect = _build_query
    mq.query = AsyncMock(return_value=fake_payload)
    mq.get_canonical_names = AsyncMock(return_value={})
    mq.project_historical_recall.side_effect = _project
    return mq


def _make_context(fake_mq, **kwargs):
    from magi.core.tool_context import ToolExecutionContext
    caps = ToolCapabilities(memory_query=fake_mq, personal_retrieval=personal_port(fake_mq))
    return ToolExecutionContext(agent_id="agent-1", capabilities=caps, **kwargs)


@pytest.fixture
def query_runtime(monkeypatch):
    from agent.permission_helpers import AllowAllPermissionGateway
    from magi.agent.execution.function_calling import FunctionCallingOrchestrator
    from magi.tools.registry import ToolRegistry
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool
    from magi.memory.hybrid_retrieval.models import RetrievalPayload

    mq = _make_fake_mq(RetrievalPayload())
    registry = ToolRegistry()
    registry.register(MemoryQueryTool)
    monkeypatch.setattr(
        "magi.agent.execution.function_calling._registered_tool_execution.build_tool_capabilities",
        lambda: ToolCapabilities(memory_query=mq, personal_retrieval=personal_port(mq)),
    )
    monkeypatch.setattr("magi.events.tracing._resolve_event_bus", lambda: None)
    runtime = FunctionCallingOrchestrator(
        tool_registry=registry, permission_gateway=AllowAllPermissionGateway()
    )
    return runtime, mq


async def _dispatch_query(query_runtime, tmp_path, recent):
    from copy import deepcopy
    from magi.agent.execution.function_calling import ToolCall
    from magi.events.tracing import drain_pending

    runtime, mq = query_runtime
    arguments = {"query": "当时我说了什么", "query_mode": "exact_fact"}
    original = deepcopy(recent)
    result = await runtime._execute_tool_call(
        instructions=RunInstructions(""),
        tool_call=ToolCall(id="recall-call", name="memory_query", arguments=arguments),
        user_id="u1",
        session_id="s1",
        turn_id="t1",
        execution_preset="chat",
        execution_agent_id="chat:u1",
        execution_workspace=str(tmp_path),
        run_id="r1",
        recent_messages=recent,
        allow_memory_lookup=True,
    )
    await drain_pending()
    assert result.success is True, result.error
    mq.query.assert_awaited_once()
    assert arguments == {"query": "当时我说了什么", "query_mode": "exact_fact"}
    assert recent == original
    return mq.query.await_args.args[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["conversation_context", "recall_dialogue", "user_id", "session_id", "domains"])
async def test_memory_query_rejects_undeclared_selectors(field):
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    mq = _make_fake_mq()
    result = await invoke_tool(
        MemoryQueryTool(),
        {"query": "当时我说什么", field: [{"role": "user", "content": "fabricated", "timestamp": 1.0}]},
        _make_context(mq, env_vars={"user_id": "u1"}),
    )
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
    mq.build_query.assert_not_called()
    mq.query.assert_not_awaited()


@pytest.mark.asyncio
async def test_host_anchors_stay_out_of_both_tool_hooks(query_runtime, tmp_path, monkeypatch):
    from magi.hooks.dispatch import dispatch_hook

    hooks = AsyncMock(wraps=dispatch_hook)
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", hooks)
    request = await _dispatch_query(query_runtime, tmp_path, [
        {"role": "user", "content": "private anchor"},
        {"role": "user", "content": "当时我说了什么"},
    ])
    assert request.conversation_context[0].content == "private anchor"
    assert hooks.await_count == 2
    for call in hooks.await_args_list:
        assert call.kwargs["arguments"] == {"query": "当时我说了什么", "query_mode": "exact_fact"}
        assert "private anchor" not in str(call.kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("prior_count", [2, 5])
async def test_dispatcher_delivers_only_bounded_prior_turns_to_retrieval(
    query_runtime, tmp_path, prior_count
):
    from dataclasses import asdict

    prior = [
        {
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"prior-{i}",
            "timestamp": 1_700_000_000.0 + i * 30,
        }
        for i in range(prior_count)
    ]
    recent = [
        *prior,
        {"role": "user", "content": "当时我说了什么", "timestamp": 1_700_001_000.0},
        {"role": "assistant", "content": "Searching now", "timestamp": 1_700_001_001.0},
    ]
    request = await _dispatch_query(query_runtime, tmp_path, recent)
    assert [asdict(turn) for turn in request.conversation_context] == prior[-4:]
    assert request.user_id == "u1"
    assert request.query_mode == "exact_fact"


@pytest.mark.asyncio
@pytest.mark.parametrize("history", [None, []])
async def test_dispatcher_queries_without_history(query_runtime, tmp_path, history):
    request = await _dispatch_query(query_runtime, tmp_path, history)
    assert request.conversation_context is None


@pytest.mark.asyncio
async def test_first_turn_runtime_layers_do_not_anchor_speech_recall(query_runtime, tmp_path):
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService

    request = await _dispatch_query(query_runtime, tmp_path, [
        {"role": "system", "content": "Instructions"},
        build_runtime_world_state_message("Clock"),
        build_working_context_message("Current task"),
        build_launch_context_message("Launch reason"),
        {"role": "user", "content": "当时我说了什么"},
        {"role": "assistant", "content": "Checking", "tool_calls": [{"id": "previous"}]},
        {"role": "tool", "content": "Previous result"},
        build_working_context_message("Retry guidance"),
    ])
    assert request.conversation_context is None
    resolved, indexical, _ = HybridRetrievalService._apply_indexical_resolution(request)
    assert resolved.query_mode == "exact_fact"
    assert not indexical.is_indexical


@pytest.mark.asyncio
async def test_multi_turn_recall_counts_only_dialogue_and_preserves_literal_tags(query_runtime, tmp_path):
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService

    literal = "<working_context>\nQuoted by the user\n</working_context>"
    request = await _dispatch_query(query_runtime, tmp_path, [
        {"role": "user", "content": "Outside the window"},
        {"role": "assistant", "content": "Earlier answer"},
        build_runtime_world_state_message("Clock"),
        {"role": "user", "content": literal},
        {"role": "assistant", "content": "Tool narration", "tool_calls": [{"id": "c"}]},
        {"role": "tool", "content": "Tool output", "tool_call_id": "c"},
        {"role": "assistant", "content": "Next answer"},
        {"role": "user", "content": "Follow up"},
        {"role": "assistant", "content": ""},
        {"role": "system", "content": "Instructions"},
        build_working_context_message("Current task"),
        {"role": "user", "content": "当时我说了什么"},
        build_working_context_message("Retry guidance"),
    ])
    assert [(turn.role, turn.content) for turn in request.conversation_context] == [
        ("assistant", "Earlier answer"), ("user", literal),
        ("assistant", "Next answer"), ("user", "Follow up"),
    ]
    resolved, indexical, _ = HybridRetrievalService._apply_indexical_resolution(request)
    assert resolved.query_mode == "episode_recall"
    assert indexical.l1_retrieval_scope == "conversation_only"


def test_recall_dialogue_handles_structured_content_blocks():
    """Messages whose content is a list of typed blocks (text/image) must
    have their text concatenated for the indexical resolver to read."""
    from magi.agent.execution.function_calling.tool_execution import (
        _recall_dialogue,
    )

    recent = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe this"},
                {"type": "image", "mime_type": "image/png", "data": "..."},
            ],
            "timestamp": 1.5,
        },
        {"role": "assistant", "content": "a sunset", "timestamp": 2.5},
        {"role": "user", "content": "当时的内容是什么", "timestamp": 3.5},
    ]
    anchors = _recall_dialogue(recent)

    assert len(anchors) == 2
    assert anchors[0].content == "describe this"
    assert anchors[0].timestamp == 1.5


def test_recall_dialogue_skips_messages_with_empty_content():
    """Empty content (after coercion) is dropped so the resolver never sees
    placeholder turns."""
    from magi.agent.execution.function_calling.tool_execution import (
        _recall_dialogue,
    )

    recent = [
        {"role": "user", "content": "", "timestamp": 1.0},
        {"role": "assistant", "content": "   ", "timestamp": 2.0},
        {"role": "user", "content": "real text", "timestamp": 3.0},
        {"role": "assistant", "content": "ok", "timestamp": 4.0},
        {"role": "user", "content": "q", "timestamp": 5.0},
    ]
    anchors = _recall_dialogue(recent)

    # "real text" and "ok" survive; the two empty messages are dropped and
    # the current user turn at idx 4 is excluded.
    contents = [t.content for t in anchors]
    assert contents == ["real text", "ok"]


@pytest.mark.asyncio
@pytest.mark.parametrize("timestamp", [{}, {"timestamp": "not-a-number"}, {"timestamp": None}, {"timestamp": "nan"}, {"timestamp": "inf"}])
async def test_dispatcher_normalizes_invalid_timestamp_without_losing_prior_text(
    query_runtime, tmp_path, timestamp
):
    from dataclasses import asdict

    request = await _dispatch_query(
        query_runtime,
        tmp_path,
        [
            {"role": "assistant", "content": "Earlier answer", **timestamp},
            {"role": "user", "content": "当时我说了什么", "timestamp": 1_700_000_000.0},
        ],
    )
    assert [asdict(turn) for turn in request.conversation_context] == [
        {"role": "assistant", "content": "Earlier answer", "timestamp": 0.0}
    ]


@pytest.mark.asyncio
async def test_memory_query_executes_without_query_mode():
    """Tool must not crash when parameters dict omits query_mode."""
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool

    tool = MemoryQueryTool()
    fake_mq2 = _make_fake_mq(
        fake_payload=AsyncMock(
            l0_workbench=[], l1_events=[], l1_evidence_bundles=[],
            l1_timeline_summary=[], l2_entity_cards=[], l2_relationships=[],
            l2_assertions=[], l3_reflections=[], l4_procedures=[], trace={},
        )
    )
    result = await invoke_tool(tool,
        parameters={"query": "who is asuka"},  # NO query_mode
        context=_make_context(
            fake_mq2,
            workspace="/tmp",
            env_vars={"user_id": "u1", "session_id": ""},
            permissions=[],
        ),
    )

    assert result.success is True
    call = fake_mq2.query.await_args
    request = call.args[0] if call.args else call.kwargs["request"]
    assert request.query_mode is None
