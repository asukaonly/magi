"""Tests for eval-support memory writer."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from magi.events.events import EventTypes
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.evidence import classify_event_evidence, resolve_l2_policy
from magi.memory.eval_support.contracts import EvalMemoryWriteRecord
from magi.memory.eval_support.writer import EvalMemoryWriter
from magi.memory.l2.extraction_profiles import resolve_extraction_profile


@pytest.mark.asyncio
async def test_writer_maps_user_and_assistant_roles_into_ingest_events() -> None:
    unified_memory = AsyncMock()
    unified_memory.ingest_event = AsyncMock(return_value={"event_id": "evt-1"})
    writer = EvalMemoryWriter(unified_memory)

    user_record = EvalMemoryWriteRecord(
        namespace="benchmark/longmemeval/run-1/q-1",
        session_id="session-1",
        turn_id="turn-1",
        timestamp=100.0,
        role="user",
        content="hello",
    )
    assistant_record = EvalMemoryWriteRecord(
        namespace="benchmark/longmemeval/run-1/q-1",
        session_id="session-1",
        turn_id="turn-2",
        timestamp=101.0,
        role="assistant",
        content="hi",
    )

    await writer.write_record(user_record)
    await writer.write_record(assistant_record)

    first_event = unified_memory.ingest_event.await_args_list[0].args[0]
    second_event = unified_memory.ingest_event.await_args_list[1].args[0]

    assert first_event.type == EventTypes.USER_MESSAGE
    assert first_event.data["user_id"] == user_record.namespace
    assert first_event.data["session_id"] == "session-1"
    assert first_event.data["content"] == "hello"
    assert first_event.data["turn_id"] == "turn-1"
    user_event = normalize_runtime_event(first_event)
    assert user_event.source == "chat"
    assert user_event.author_type == "user"
    assert first_event.metadata["eval_namespace"] == user_record.namespace
    profile = resolve_extraction_profile(user_event)
    assert profile.profile_id == "chat.user_message"
    assert profile.allow_assertion

    assert second_event.type == EventTypes.AI_RESPONSE
    assert second_event.data["user_id"] == assistant_record.namespace
    assert second_event.data["session_id"] == "session-1"
    assert second_event.data["content"] == "hi"
    assert second_event.data["turn_id"] == "turn-2"
    assistant_event = normalize_runtime_event(second_event)
    assert assistant_event.source == "chat"
    assert assistant_event.author_type == "assistant"
    assistant_policy = resolve_l2_policy(classify_event_evidence(assistant_event))
    assert not assistant_policy.allow_assertion_write


@pytest.mark.asyncio
async def test_writer_maps_external_role_into_observation_event() -> None:
    unified_memory = AsyncMock()
    unified_memory.ingest_event = AsyncMock(return_value={"event_id": "evt-1"})
    writer = EvalMemoryWriter(unified_memory)

    record = EvalMemoryWriteRecord(
        namespace="benchmark/locomo/run-1/conv-1",
        session_id="session-1",
        turn_id="D1:1",
        timestamp=100.0,
        role="external",
        content='Caroline said, "I like counseling."',
    )

    await writer.write_record(record)

    event = unified_memory.ingest_event.await_args.args[0]

    assert event.type == "BenchmarkExternalObservation"
    assert event.data["author_type"] == "external"
    assert event.data["user_id"] == record.namespace
    assert event.data["session_id"] == "session-1"
    assert event.data["content"] == 'Caroline said, "I like counseling."'

    memory_event = normalize_runtime_event(event)
    assert memory_event.source == "benchmark.eval_support"
    assert resolve_extraction_profile(memory_event).profile_id == "source.default"
    classification = classify_event_evidence(memory_event)
    policy = resolve_l2_policy(classification)

    assert memory_event.author_type == "external"
    assert memory_event.memory_domain.label == "external_activity"
    assert classification.evidence_class == "external_observation"
    assert policy.l1_retrieval_scope == "fact_authoritative"
    assert policy.allow_graph_write is True
    assert policy.allow_snapshot_impact is False


@pytest.mark.asyncio
async def test_writer_preserves_input_order_when_writing_multiple_records() -> None:
    unified_memory = AsyncMock()
    unified_memory.ingest_event = AsyncMock(return_value={"event_id": "evt-1"})
    writer = EvalMemoryWriter(unified_memory)
    records = [
        EvalMemoryWriteRecord(
            namespace="benchmark/longmemeval/run-1/q-1",
            session_id="session-1",
            turn_id=f"turn-{index}",
            timestamp=float(index),
            role="user",
            content=f"msg-{index}",
        )
        for index in [2, 1, 3]
    ]

    await writer.write_records(records)

    written_turn_ids = [call.args[0].data["turn_id"] for call in unified_memory.ingest_event.await_args_list]
    assert written_turn_ids == ["turn-1", "turn-2", "turn-3"]
