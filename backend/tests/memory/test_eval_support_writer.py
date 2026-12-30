"""Tests for eval-support memory writer."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from magi.events.events import EventTypes
from magi.memory.event_contracts import MemoryEvent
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
        metadata={
            "user_id": "other", "session_id": "other", "turn_id": "other", "task_id": "other",
            "media_path": "/other", "idempotency_key": "reused", "source_item_id": "forged",
        },
    )
    assistant_record = EvalMemoryWriteRecord(
        namespace="benchmark/longmemeval/run-1/q-1",
        session_id="session-1",
        turn_id="turn-2",
        timestamp=101.0,
        role="assistant",
        content="hi",
    )

    await writer.write_records(namespace=user_record.namespace, records=[user_record, assistant_record])

    user_event = unified_memory.ingest_event.await_args_list[0].args[0]
    assistant_event = unified_memory.ingest_event.await_args_list[1].args[0]

    assert isinstance(user_event, MemoryEvent)
    assert user_event.event_type == EventTypes.USER_MESSAGE
    assert user_event.user_id == user_record.namespace
    assert user_event.session_id == "session-1"
    assert user_event.content == "hello"
    assert user_event.turn_id == "turn-1"
    assert user_event.source == "chat"
    assert user_event.author_type == "user"
    assert user_event.correlation_id == "turn-1"
    assert (user_event.media_path, user_event.task_id, user_event.source_item_id, user_event.idempotency_key) == (
        None, None, None, None,
    )
    profile = resolve_extraction_profile(user_event)
    assert profile.profile_id == "chat.user_message"
    assert profile.allow_assertion

    assert isinstance(assistant_event, MemoryEvent)
    assert assistant_event.event_type == EventTypes.AI_RESPONSE
    assert assistant_event.user_id == assistant_record.namespace
    assert assistant_event.session_id == "session-1"
    assert assistant_event.content == "hi"
    assert assistant_event.turn_id == "turn-2"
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

    await writer.write_records(namespace=record.namespace, records=[record])

    event = unified_memory.ingest_event.await_args.args[0]

    assert isinstance(event, MemoryEvent)
    assert event.event_type == "BenchmarkExternalObservation"
    assert event.user_id == record.namespace
    assert event.session_id == "session-1"
    assert event.content == 'Caroline said, "I like counseling."'

    assert event.source == "benchmark.eval_support"
    assert resolve_extraction_profile(event).profile_id == "source.default"
    classification = classify_event_evidence(event)
    policy = resolve_l2_policy(classification)

    assert event.author_type == "external"
    assert event.memory_domain.label == "external_activity"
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

    await writer.write_records(namespace=records[0].namespace, records=records)

    written_turn_ids = [call.args[0].turn_id for call in unified_memory.ingest_event.await_args_list]
    assert written_turn_ids == ["turn-1", "turn-2", "turn-3"]
