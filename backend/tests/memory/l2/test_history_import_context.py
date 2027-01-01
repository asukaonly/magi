"""Tests for history-import chat reply-chain and per-event context hydration."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from _shared.memory_model_transport import summary_transport
from _shared.memory_stores import build_l1_store
from memory.l1.test_provider_search import storage as storage

from magi.db.storage_proxy import EventRepositoryProxy
from magi.memory.event_contracts import (
    ContentType,
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from magi.memory.evidence import classify_event_evidence, resolve_l2_extraction_policy
from magi.memory.history_imports.import_contracts import HISTORY_IMPORT_SOURCE
from magi.memory.l2.llm_service import L2LLMService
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
    speaker_id: str | None = None,
    speaker_name: str | None = None,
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
                "speaker_id": speaker_id,
                "speaker_name": speaker_name,
                "historical": True,
            }
        }
        if source == HISTORY_IMPORT_SOURCE
        else {},
    )


async def test_imported_speakers_follow_host_identity_across_interleaved_topics(storage) -> None:
    _, _, store = storage
    session = "history_import:group:month"
    for seq, (speaker, name, content) in enumerate((
        ("hip_first", "SharedNickname", "我想去金泽。"),
        ("hip_second", "SharedNickname", "我在考虑离职。"),
        ("hip_first", "RenamedSpeaker", "打算春天出发。"),
    ), 1):
        await store.store(_chat_event(
            event_id=f"ext-{seq}", session_id=session, seq=seq, timestamp=1000 + seq,
            author_type="external", message_key=f"msg-{seq}", content=content,
            speaker_id=speaker, speaker_name=name,
        ))
    reply = _chat_event(
        event_id="reply", session_id=session, seq=4, timestamp=1004, author_type="user",
        message_key="reply", content="我也是。", parent_message_key="msg-2",
    )
    context = await L2Pipeline(None, l1_store=store).context.load_history_import_batch_context_messages([reply])
    prompt = render_phase1_extract_prompt(
        event_window=L2EventWindow(events=[L2BatchEvent.from_dict(reply.to_dict())]),
        focal_subject={"entity_ref": "user:self", "entity_type": "user"},
        context_messages=context,
    )
    assert "[EXTERNAL] [#C1] [seq=1] [speaker=P1] 我想去金泽。" in prompt
    assert "[EXTERNAL] [#C2] [seq=2] [speaker=P2] 我在考虑离职。" in prompt
    assert "[EXTERNAL] [#C3] [seq=3] [speaker=P1] 打算春天出发。" in prompt
    assert "(replying to #C2)" in prompt
    assert "### [USER] [#E1]" in prompt
    assert "Keep interleaved topics separate" in prompt
    assert all(token not in prompt for token in ("SharedNickname", "RenamedSpeaker", "hip_first", "hip_second"))


@pytest.mark.parametrize("parent_key", [None, "previous-month-only"])
async def test_imported_reply_cannot_borrow_a_parent_across_months(storage, parent_key) -> None:
    _, _, store = storage
    await store.store(_chat_event(
        event_id="before", session_id="group:month1", seq=1, timestamp=1000,
        author_type="external", message_key="previous-month-only", content="我想去金泽。",
        speaker_id="hip_first",
    ))
    await store.store(_chat_event(
        event_id="near", session_id="group:month2", seq=1, timestamp=1001,
        author_type="external", message_key="next-topic", content="我在考虑离职。",
        speaker_id="hip_second",
    ))
    reply = _chat_event(
        event_id="reply", session_id="group:month2", seq=2, timestamp=1002, author_type="user",
        message_key="msg-2", content="我也是。", parent_message_key=parent_key,
    )
    context = await L2Pipeline(None, l1_store=store).context.load_history_import_batch_context_messages([reply])
    prompt = render_phase1_extract_prompt(
        event_window=L2EventWindow(events=[L2BatchEvent.from_dict(reply.to_dict())]),
        focal_subject={"entity_ref": "user:self", "entity_type": "user"},
        context_messages=context,
    )
    assert "[speaker=P1] 我在考虑离职。" in prompt
    assert "金泽" not in prompt
    assert "(replying to #" not in prompt
    assert "Never infer a reply from adjacency alone" in prompt
    assert "omit the claim" in prompt


@pytest.mark.parametrize("local", [True, False])
async def test_imported_speaker_labels_follow_recipient_filtering(local) -> None:
    reply = _chat_event(
        event_id="reply", session_id="group:month2", seq=6, timestamp=1006, author_type="user",
        message_key="msg-6", content="我也是。", parent_message_key="private-parent",
    )
    context = [
        {
            "event_id": f"ext-{n}",
            "role": "external",
            "session_seq": n,
            "content": content,
            "reply_target_for": ["reply"] if n == 1 else [],
            "metadata_json": {
                "exclude_from_llm": n == 1,
                "history_import": {"speaker_id": speaker, "speaker_name": "HiddenNickname"},
            },
        }
        for n, (speaker, content) in enumerate((
            ("hip_private", "PRIVATE_TURN"),
            ("hip_visible", "PUBLIC_TURN"),
            (None, "UNKNOWN_A"),
            ("  ", "UNKNOWN_B"),
            ("hip_visible", "FOLLOW_UP"),
        ), 1)
    ]
    empty = json.dumps({"entities": [], "resolved_refs": [], "fact_claims": []})
    async with summary_transport(local=local, replies=[empty]) as (pool, bodies):
        await L2LLMService(pool).extract_phase1(
            event_window=L2EventWindow(events=[L2BatchEvent.from_dict(reply.to_dict())]),
            focal_subject={"entity_ref": "user:self", "entity_type": "user"},
            context_messages=context,
        )
    assert len(bodies) == 1
    assert all(token not in bodies[0] for token in ("hip_private", "hip_visible", "HiddenNickname"))
    prompt = json.loads(bodies[0])["messages"][-1]["content"]
    assert ("PRIVATE_TURN" in prompt) is local
    known = "P2" if local else "P1"
    assert f"[speaker={known}] PUBLIC_TURN" in prompt
    assert f"[speaker={known}] FOLLOW_UP" in prompt
    assert f"[speaker=unknown-{3 if local else 2}] UNKNOWN_A" in prompt
    assert f"[speaker=unknown-{4 if local else 3}] UNKNOWN_B" in prompt
    assert ("(replying to #C1)" in prompt) is local
    assert "private-parent" not in prompt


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
        policy_1 = resolve_l2_extraction_policy(classification_1)
        classification_2 = classify_event_evidence(user_second)
        policy_2 = resolve_l2_extraction_policy(classification_2)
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


@pytest.mark.parametrize("scoped", [True, False])
@pytest.mark.parametrize("explicit_parent", [True, False])
async def test_import_context_through_selected_storage_session(storage, scoped, explicit_parent):
    provider, opened, store = storage
    if not scoped:
        store.event_repository = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
    session = "history_import:chat:one"
    child = _chat_event(
        event_id="reply", session_id=session, seq=51, timestamp=500, author_type="user",
        message_key="child", content="Yes", parent_message_key="parent" if explicit_parent else None,
    )
    parent = _chat_event(
        event_id="parent", session_id=session, seq=1, timestamp=100, author_type="external",
        message_key="parent", content="Earlier question",
    )
    previous = _chat_event(
        event_id="previous", session_id=session, seq=50, timestamp=499, author_type="external",
        message_key="previous", content="Related context",
    )
    for event in (
        parent, previous, child,
        replace(parent, event_id="other-session", session_id="another", idempotency_key="session"),
        replace(parent, event_id="other-owner", user_id="another", idempotency_key="owner"),
    ):
        await store.store(event)

    context = L2Pipeline(None, l1_store=store).context
    provider.calls.clear()
    rows = await context.load_history_import_batch_context_messages([child])
    assert [(call.repository, call.operation) for call in provider.calls] == [
        ("event_search", "query_import_context") if scoped else ("events", "query_events")
    ]
    expected = ["parent", "previous"] if explicit_parent else ["previous"]
    assert [row["event_id"] for row in rows] == expected
    assert [row["event_id"] for row in await context.load_history_import_batch_context_messages(
        [child], max_context_messages=1,
    )] == expected[:1]
    assert not await context.load_history_import_batch_context_messages([child], max_context_messages=0)


async def test_closed_import_session_cannot_silently_use_another_reader(storage):
    provider, opened, store = storage
    await provider.close(opened.session_id)
    provider.calls.clear()
    with pytest.raises(ValueError, match="Storage operation was rejected"):
        await store.query_import_context(session_id="chat", user_id="me", session_seqs={1}, message_keys=set())
    assert [call.operation for call in provider.calls] == ["query_import_context"]


def test_reply_label_never_points_forward_or_across_sessions():
    def turn(session: str, key: str, parent: str | None = None) -> L2BatchEvent:
        return L2BatchEvent(
            event_id=key, session_id=session, content=key,
            metadata_json={"history_import": {"message_key": key, "parent_message_key": parent}},
        )

    window = L2EventWindow(
        event_ids=["a", "b", "c"],
        events=[turn("s", "a", "b"), turn("s", "b"), turn("t", "c", "b")],
        summary=L2EventWindowSummary(event_count=3),
    )
    prompt = render_phase1_extract_prompt(
        event_window=window, focal_subject={"entity_ref": "user:local_user", "entity_type": "user"},
    )
    assert "(replying to #" not in prompt


async def test_base_session_resolves_exact_key_on_next_import_page(storage):
    provider, opened, store = storage
    store.event_repository = EventRepositoryProxy(provider, opened.model_copy(update={"capabilities": frozenset()}))
    for seq in range(101):
        await store.store(_chat_event(
            event_id=f"m{seq}", session_id="chat", seq=seq, timestamp=1000 + seq, author_type="external",
            message_key="Key/甲" if seq == 0 else f"key/甲{seq}", content="Imported message",
        ))
    provider.calls.clear()
    found = await store.query_import_context(
        user_id="local_user", session_id="chat", session_seqs={100}, message_keys={"Key/甲"},
    )
    assert {row["event_id"] for row in found} == {"m0", "m100"}
    assert [call.arguments["query"]["offset"] for call in provider.calls] == [0, 100]
