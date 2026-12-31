"""Tests for history-import chat reply-chain and per-event context hydration."""

from __future__ import annotations

from _shared.memory_stores import build_l1_store

import pytest

from magi.memory.event_contracts import (
    ContentType,
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from magi.memory.evidence import classify_event_evidence, resolve_l2_policy
from magi.memory.history_imports.import_contracts import HISTORY_IMPORT_SOURCE
from magi.memory.l2.models import L2BatchEvent, L2EventWindow, L2EventWindowSummary
from magi.memory.l2.pipeline import L2Pipeline
from magi.memory.l2.pipeline.prompts import render_phase1_extract_prompt

HISTORY_CHAT_EVENT_TYPE = "history_import.chat"


def _chat_event(
    *,
    event_id: str,
    session_id: str,
    seq: int,
    timestamp: float,
    author_type: str,
    content: str,
    message_key: str,
    parent_message_key: str | None = None,
    source: str = HISTORY_IMPORT_SOURCE,
    event_type: str = HISTORY_CHAT_EVENT_TYPE,
) -> MemoryEvent:
    is_user = author_type == "user"
    return MemoryEvent(
        event_id=event_id,
        correlation_id=f"corr:{event_id}",
        timestamp=timestamp,
        created_at=timestamp,
        event_type=event_type,
        source=source,
        source_item_id=f"item:{event_id}",
        memory_domain=MemoryDomain.USER_AUTHORED if is_user else MemoryDomain.INTERACTION,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=is_user,
        tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.COMPRESSIBLE,
        session_id=session_id,
        turn_id=None,
        session_seq=seq,
        user_id="local_user",
        task_id=None,
        content=content,
        author_type=author_type,
        content_type=ContentType.TEXT.label,
        importance_score=0.72 if is_user else 0.3,
        level=0,
        idempotency_key=f"idem:{event_id}",
        metadata_json={
            "history_import": {
                "message_key": message_key,
                "parent_message_key": parent_message_key,
                "historical": True,
            }
        }
        if source == HISTORY_IMPORT_SOURCE
        else {},
    )


@pytest.mark.asyncio
async def test_history_import_batch_hydrates_distant_reply_parent_and_adjacent_turn(tmp_path) -> None:
    l1 = build_l1_store(db_path=str(tmp_path / "l1.db"))
    await l1.initialize()
    try:
        base_ts = 1_757_600_000.0
        session_id = "history_import:qq:group_b"

        # seq 1: distant counterpart question (22 turns before user's reply)
        parent_q = _chat_event(
            event_id="evt_parent_q",
            session_id=session_id,
            seq=1,
            timestamp=base_ts,
            author_type="external",
            content="金泽逛啥了都",
            message_key="msg_1",
        )
        await l1.store(parent_q)

        # seq 2..22: 21 intervening noisy messages
        for idx in range(2, 23):
            await l1.store(
                _chat_event(
                    event_id=f"evt_noise_{idx}",
                    session_id=session_id,
                    seq=idx,
                    timestamp=base_ts + idx * 10,
                    author_type="external",
                    content=f"闲聊消息 {idx}",
                    message_key=f"msg_{idx}",
                )
            )

        # seq 23: user replies explicitly to msg_1 (gap = 22)
        user_reply = _chat_event(
            event_id="evt_user_reply",
            session_id=session_id,
            seq=23,
            timestamp=base_ts + 300,
            author_type="user",
            content="兼六园 金泽城",
            message_key="msg_23",
            parent_message_key="msg_1",
        )
        await l1.store(user_reply)

        # seq 24: unrelated counterpart message 2 hours later (outside 10-min gap)
        stale_turn = _chat_event(
            event_id="evt_stale_turn",
            session_id=session_id,
            seq=24,
            timestamp=base_ts + 7200,
            author_type="external",
            content="很早之前的话题",
            message_key="msg_24",
        )
        await l1.store(stale_turn)

        # seq 25: immediate counterpart prompt 30s before second user turn
        near_prompt = _chat_event(
            event_id="evt_near_prompt",
            session_id=session_id,
            seq=25,
            timestamp=base_ts + 10_000,
            author_type="external",
            content="你更喜欢哪种风格？",
            message_key="msg_25",
        )
        await l1.store(near_prompt)

        # seq 26: second user message in same batch (no explicit parent_message_key)
        user_second = _chat_event(
            event_id="evt_user_second",
            session_id=session_id,
            seq=26,
            timestamp=base_ts + 10_030,
            author_type="user",
            content="更喜欢 op",
            message_key="msg_26",
        )
        await l1.store(user_second)

        # seq 27: future message that must never be hydrated even if referenced
        future_msg = _chat_event(
            event_id="evt_future",
            session_id=session_id,
            seq=27,
            timestamp=base_ts + 10_100,
            author_type="external",
            content="未来的消息",
            message_key="msg_27",
        )
        await l1.store(future_msg)

        pipeline = L2Pipeline(None, l1_store=l1)
        classification_1 = classify_event_evidence(user_reply)
        policy_1 = resolve_l2_policy(classification_1)
        classification_2 = classify_event_evidence(user_second)
        policy_2 = resolve_l2_policy(classification_2)
        context_messages, _history = await pipeline.extraction._load_batch_contexts(
            user_second,
            policy_2,
            [(user_reply, classification_1, policy_1), (user_second, classification_2, policy_2)],
            [user_reply.event_id, user_second.event_id],
        )

        hydrated_ids = [msg["event_id"] for msg in context_messages]
        assert "evt_parent_q" in hydrated_ids
        assert "evt_near_prompt" in hydrated_ids
        assert "evt_stale_turn" not in hydrated_ids
        assert "evt_future" not in hydrated_ids
        assert "evt_user_reply" not in hydrated_ids
        assert "evt_user_second" not in hydrated_ids
        # Chronological ordering is preserved.
        assert hydrated_ids.index("evt_parent_q") < hydrated_ids.index("evt_near_prompt")

        # Prompt rendering surfaces explicit reply target labels without breaking event headers.
        window = L2EventWindow(
            event_ids=[user_reply.event_id, user_second.event_id],
            events=[
                L2BatchEvent.from_dict(user_reply.to_dict()),
                L2BatchEvent.from_dict(user_second.to_dict()),
            ],
            summary=L2EventWindowSummary(event_count=2, session_id=session_id, user_id="local_user"),
        )
        prompt = render_phase1_extract_prompt(
            event_window=window,
            focal_subject={"entity_ref": "user:local_user", "entity_type": "user"},
            context_messages=context_messages,
        )
        assert "(replying to #C1)" in prompt
        assert "[#C1]" in prompt and "金泽逛啥了都" in prompt
        assert "### [USER] [#E1]" in prompt
        assert "### [USER] [#E2]" in prompt
    finally:
        await l1.shutdown()


@pytest.mark.asyncio
async def test_history_import_reply_parent_rejects_future_message(tmp_path) -> None:
    l1 = build_l1_store(db_path=str(tmp_path / "l1.db"))
    await l1.initialize()
    try:
        session_id = "history_import:qq:causal"
        user_msg = _chat_event(
            event_id="evt_u1",
            session_id=session_id,
            seq=1,
            timestamp=1_757_600_000.0,
            author_type="user",
            content="测试因果边界",
            message_key="msg_1",
            parent_message_key="msg_2",
        )
        later_msg = _chat_event(
            event_id="evt_ext2",
            session_id=session_id,
            seq=2,
            timestamp=1_757_600_010.0,
            author_type="external",
            content="更晚的消息",
            message_key="msg_2",
        )
        await l1.store(user_msg)
        await l1.store(later_msg)

        pipeline = L2Pipeline(None, l1_store=l1)
        context_messages = await pipeline.context.load_history_import_batch_context_messages(
            [user_msg],
            exclude_event_ids=[user_msg.event_id],
        )
        assert context_messages == []
    finally:
        await l1.shutdown()


def test_render_phase1_prompt_links_in_batch_reply_target() -> None:
    e1 = L2BatchEvent(
        event_id="evt_1",
        content="今天去金泽",
        timestamp=1_757_600_000.0,
        author_type="user",
        metadata_json={"history_import": {"message_key": "m1"}},
    )
    e2 = L2BatchEvent(
        event_id="evt_2",
        content="刚逛完兼六园",
        timestamp=1_757_600_120.0,
        author_type="user",
        metadata_json={"history_import": {"message_key": "m2", "parent_message_key": "m1"}},
    )
    window = L2EventWindow(
        event_ids=["evt_1", "evt_2"],
        events=[e1, e2],
        summary=L2EventWindowSummary(event_count=2, session_id="s1", user_id="u1"),
    )
    prompt = render_phase1_extract_prompt(
        event_window=window,
        focal_subject={"entity_ref": "user:u1", "entity_type": "user"},
    )
    assert "(replying to #E1)" in prompt
