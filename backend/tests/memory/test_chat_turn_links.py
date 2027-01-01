"""Exercise chat links through actual projected originals with optional memory layers off."""

from dataclasses import replace
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from _shared.memory_stores import build_memory_store
from magi.chat.projector import ChatProjector
from magi.events.events import EventTypes
from magi.memory.chat_turn_links import ChatTurnLink, chat_turn_pairs
from magi.memory.event_translation import translate
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.retained_governance import history_references
from magi.memory.source_event_governance import tombstone_source_event_ids
from magi.memory.unified_store import MemoryStoreTuning

_OWNER = {"user_id": "u1", "session_id": "s1"}
_ANSWER = ChatTurnLink("second", "first", "answers")


@pytest.fixture
async def memory(tmp_path, request):
    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"),
        l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"),
        enable_l0=False, enable_l2=getattr(request, "param", False), enable_l3=False, enable_l4=False,
        tuning=MemoryStoreTuning(enable_l1_vectors=False, enable_l2_vectors=False, async_embeddings=False),
    )
    await store.initialize(start_workers=False)
    try:
        yield store
    finally:
        await store.shutdown()


async def _turn(memory, turn_id, start, *, owner=_OWNER, content=("周五分享", "后来顺利吗？"), private_role=None):
    bus = AsyncMock()
    projector = ChatProjector(event_bus=bus)
    ids = []
    for offset, (role, project) in enumerate((
        ("user", projector.project_user_message), ("assistant", projector.project_assistant_message),
    )):
        message = f"{owner['session_id']}:{turn_id}:{role}"
        await project(**owner, message_id=message, turn_id=turn_id, created_at_ms=(start + offset) * 1000,
                      content=content[offset], **({"standalone_text": True} if role == "user" else {}))
        event = translate(bus.publish.await_args.args[0])
        if private_role == role:
            event = replace(event, metadata_json={"exclude_from_llm": True})
        stored = await memory.ingest_event(event)
        ids.append(stored["event_id"])
    return ids


async def _link(memory, **kwargs):
    older = await _turn(memory, "first", 10, **kwargs)
    newer = await _turn(memory, "second", 20, content=("很顺利，还收到了反馈", "太好了"))
    async with memory.memory_operation_guard():
        assert await memory.store_chat_turn_links(**_OWNER, links=[_ANSWER]) == 1
    return older, newer


async def _count(memory):
    async with aiosqlite.connect(memory.memory_db_path) as db:
        return (await db.execute_fetchall("SELECT COUNT(*) FROM chat_turn_links"))[0][0]


async def test_bidirectional_links_preserve_role_and_exact_message_identity(memory):
    older, newer = await _link(memory)
    assert await memory.store_chat_turn_links(**_OWNER, links=[_ANSWER]) == 0
    assert await _count(memory) == 1
    result = await memory.linked_chat_events(user_id="u1", event_ids=older + newer)
    for anchor in older + newer:
        pair = result[anchor]
        assert [row["event_id"] for row in pair] == (newer if anchor in older else older)
        assert [row["author_type"] for row in pair] == ["user", "assistant"]
        assert [row["event_type"] for row in pair] == [EventTypes.USER_MESSAGE, EventTypes.AI_RESPONSE]
        assert pair[0]["chat_direction"] == ("later" if anchor in older else "earlier")
        assert pair[0]["turn_id"] == pair[1]["turn_id"] == ("second" if anchor in older else "first")
        assert pair[0]["chat_relation"] == pair[1]["chat_relation"] == "answers"
        assert pair[1]["l1_retrieval_scope"] == "conversation_only"
        assert pair[1]["session_id"] == "s1"
        assert pair[1]["source_item_id"] == f"s1:{pair[1]['turn_id']}:assistant"
    assert not await memory.linked_chat_events(user_id="u2", event_ids=older)
    assert not await memory.linked_chat_events(user_id="u1", event_ids=older, limit_per_event=0)


async def test_no_chain_expansion_and_newest_first_per_anchor(memory):
    older, newer = await _link(memory)
    last = await _turn(memory, "last", 30)
    assert await memory.store_chat_turn_links(**_OWNER, links=[
        ChatTurnLink("last", "second", "resumes"),
    ]) == 1
    result = await memory.linked_chat_events(user_id="u1", event_ids=older + newer)
    assert [row["event_id"] for row in result[older[0]]] == newer
    assert [row["event_id"] for row in result[newer[1]]] == last
    result = await memory.linked_chat_events(user_id="u1", event_ids=newer, limit_per_event=2)
    assert [row["event_id"] for row in result[newer[1]]] == last + older


async def test_invalid_ambiguous_or_cross_session_turns_do_not_link(memory):
    first = await _turn(memory, "first", 10)
    second = await _turn(memory, "second", 20, owner={"user_id": "u1", "session_id": "other"})
    assert not await memory.store_chat_turn_links(**_OWNER, links=[_ANSWER])
    assert not await memory.linked_chat_events(user_id="u1", event_ids=first + second)
    await _turn(memory, "second", 20)
    assert not await memory.store_chat_turn_links(**_OWNER, links=[
        ChatTurnLink("first", "second", "answers"), ChatTurnLink("first", "first", "answers"),
        ChatTurnLink("second", "first", "invented"), ChatTurnLink("second", "missing", "resumes"),
    ])
    assert not await memory.store_chat_turn_links(user_id="u2", session_id="s1", links=[_ANSWER])
    rows = await memory.l1.fetch_events(first)
    assert set(chat_turn_pairs(rows[::-1], **_OWNER)) == {"first"}
    for patch in (
        {"source": "import"}, {"author_type": "user"}, {"idempotency_key": "other"},
        {"source_item_id": None}, {"deleted_at": 99}, {"l1_retrieval_scope": "audit_only"},
        {"event_type": EventTypes.USER_MESSAGE}, {"session_seq": 0}, {"timestamp": 1},
    ):
        assert not chat_turn_pairs([rows[0], {**rows[1], **patch}], **_OWNER)
    original = await memory.l1.get_memory_event(first[1])
    await memory.l1.store(replace(original, event_id="second-bubble", source_item_id="extra", idempotency_key="extra"))
    assert not await memory.store_chat_turn_links(**_OWNER, links=[_ANSWER])


@pytest.mark.parametrize("private_role", ["user", "assistant"])
async def test_hidden_sibling_or_neighbor_suppresses_whole_group(memory, private_role):
    older, newer = await _link(memory, private_role=private_role)
    assert not await memory.linked_chat_events(user_id="u1", event_ids=older + newer)
    assert await memory.linked_chat_events(user_id="u1", event_ids=newer, is_local_llm=True)
    with bind_retained_scope(RetainedSourceScope(("restricted",), lambda row: row["event_id"] != newer[1])):
        assert not await memory.linked_chat_events(user_id="u1", event_ids=older + newer, is_local_llm=True)


@pytest.mark.parametrize("withdrawn", [0, 1, 2, 3])
async def test_removing_either_message_on_either_end_erases_link(memory, withdrawn):
    older, newer = await _link(memory)
    deleted = (older + newer)[withdrawn]
    row = await memory.l1.get_event(deleted)
    await memory.forget_chat_message_source(
        **_OWNER, turn_id=row["turn_id"], message_id=row["source_item_id"],
        source="chat", event_type=row["event_type"],
    )
    assert await _count(memory) == 0
    assert not await memory.store_chat_turn_links(**_OWNER, links=[_ANSWER])
    assert not await memory.linked_chat_events(user_id="u1", event_ids=older + newer)


async def test_correction_blocks_navigation_even_without_l2(memory):
    older, newer = await _link(memory)
    async with aiosqlite.connect(memory.memory_db_path) as db:
        await db.execute("""INSERT INTO memory_corrections(
            correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
            correction_kind,before_json,source_event_id,created_at
        ) VALUES('fix','request','u1','assertion','target','slot','finger','record_error','{}','new',1)""")
        await db.execute("""INSERT INTO memory_correction_evidence_events(correction_id,event_id,target_kind,created_at)
            VALUES('fix',?,'assertion',1)""", (older[1],))
        await db.commit()
    assert not await memory.linked_chat_events(user_id="u1", event_ids=older + newer)
    await _turn(memory, "last", 30)
    assert not await memory.store_chat_turn_links(
        **_OWNER, links=[ChatTurnLink("last", "first", "resumes")],
    )


async def test_message_identity_barrier_applies_before_source_cleanup(memory):
    older, newer = await _link(memory)
    row = await memory.l1.get_active_event(newer[1])
    message_refs = [ref for ref in history_references(row) if ref.startswith("source-item:")]
    assert message_refs
    async with aiosqlite.connect(memory.memory_db_path) as db:
        await tombstone_source_event_ids(db, event_ids=message_refs, reason="test", created_at=100.0)
        await db.commit()
    assert await memory.l1.get_active_event(newer[1])
    assert not await memory.linked_chat_events(user_id="u1", event_ids=older + newer)


async def test_session_forgetting_removes_links(memory):
    await _link(memory)
    await memory.forget_chat_session_sources(**_OWNER)
    assert await _count(memory) == 0


@pytest.mark.parametrize("memory", [True, False], indirect=True)
async def test_retaining_raw_events_still_removes_links_for_forgotten_period(memory):
    older, newer = await _link(memory)
    if memory.l2 is None:
        # The existing L2 cleanup stage cannot finish. The durable barrier must
        # already have removed links, even in this interrupted state.
        with pytest.raises(RuntimeError, match="L2 store is required to forget a time range"):
            await memory.forget_time_range_memory(start=10, end=11, delete_l1_events=False)
    else:
        await memory.forget_time_range_memory(start=10, end=11, delete_l1_events=False)
    assert await memory.l1.get_active_event(older[0])
    assert await _count(memory) == 0
    assert not await memory.store_chat_turn_links(**_OWNER, links=[_ANSWER])
    assert not await memory.linked_chat_events(user_id="u1", event_ids=older + newer)


async def test_archived_assistant_is_resolved_only_by_its_original_identity(memory):
    older, newer = await _link(memory)
    await memory._archive_l1_event(await memory.l1.get_active_event(older[1]), archived_at=100.0)
    await memory.l1.mark_deleted(older[1])
    found = await memory.linked_chat_events(user_id="u1", event_ids=newer)
    assert found[newer[0]][1]["event_id"] == older[1]
    assert found[newer[0]][1]["archived"]
    await memory.forget_source_event(older[1])
    assert await _count(memory) == 0


async def test_clear_erases_links_when_l2_is_off(memory):
    await _link(memory)
    await memory.clear_all_memory()
    assert await _count(memory) == 0
