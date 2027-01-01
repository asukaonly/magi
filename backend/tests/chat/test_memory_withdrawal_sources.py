"""Scope and completeness of exact-source chat memory withdrawals."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio

from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from magi.chat.memory_withdrawal import _source_match, withdraw_chat_memory
from magi.chat.projector import ChatProjector
from magi.memory.event_translation import translate


@pytest_asyncio.fixture
async def sources(tmp_path):
    path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(path)
    store = build_memory_store(
        persist_dir=str(tmp_path),
        l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=path,
        enable_l0=False,
        enable_l2=False,
        enable_l3=False,
        enable_l4=False,
    )
    await store.initialize(start_workers=False)

    async def publish(event):
        await store.ingest_event(translate(event))
        return True

    projector = ChatProjector(event_bus=SimpleNamespace(publish=publish))

    async def add(key, text, *, user="owner", timestamp=1700000000, standalone=True):
        await projector.project_user_message(
            message_id=key,
            session_id=f"session-{key}",
            turn_id=f"turn-{key}",
            user_id=user,
            content=text, standalone_text=standalone,
            created_at_ms=int(timestamp * 1000),
        )
        return await store.l1.find_event_id_by_idempotency(
            source="chat",
            event_type="UserMessage",
            idempotency_key=key,
        )

    try:
        yield store, add
    finally:
        await store.shutdown()


@pytest.mark.asyncio
async def test_archived_original_and_live_correction_share_one_scoped_withdrawal(sources):
    store, add = sources
    old = await add("a", "记住，我的停车位是 B27。", timestamp=1600000000)
    new = await add("b", "停车位换成 D16 了。")
    others = [
        await add("c", "我的停车位是 F44。", user="other"),
        await add("d", "我朋友的储物柜是 E22。"),
        await add("e", "停车位换成 A19 了。", timestamp=1800000000),
    ]
    await store._archive_l1_event(await store.l1.get_active_event(old), archived_at=time.time())
    assert await store.l1.mark_deleted(old)

    result = await withdraw_chat_memory(store, user_id="owner", topic="停车位", before=1750000000)
    assert result.status == "withdrawn" and set(result.event_ids) == {old, new}
    assert not (await store.archives.search(event_ids=(old,), layer="l1")).items
    assert not await store.l1.get_active_event(new)
    for event_id in others:
        assert await store.l1.get_active_event(event_id)
    # Projecting the same chat source again must not resurrect the archived value.
    await add("a", "记住，我的停车位是 B27。")
    assert not await store.l1.query_events(user_id="owner", source_item_id="a")


@pytest.mark.asyncio
async def test_mixed_message_aborts_all_sources_before_deletion(sources):
    store, add = sources
    original = await add("a", "我的停车位是 B27。")
    mixed = await add("b", "我的停车位是 D16，储物柜是 F44。")
    result = await withdraw_chat_memory(store, user_id="owner", topic="停车位", before=1800000000)
    assert result.status == "ambiguous" and not result.event_ids
    assert {ref for ref, _ in result.review_sources} == {original, mixed}
    for event_id in (original, mixed):
        assert await store.l1.get_active_event(event_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("modifier", ["我之前的", "新的", "小林的", "我朋友的"])
async def test_uncertain_possessor_preserves_all_originals(sources, modifier):
    store, add = sources
    previous = await add("a", modifier + "停车位是 A16。")
    current = await add("b", "我的停车位是 B27。")
    result = await withdraw_chat_memory(store, user_id="owner", topic="停车位", before=1800000000)
    assert result.status == "ambiguous" and not result.event_ids
    for event_id in (previous, current):
        assert await store.l1.get_active_event(event_id)


@pytest.mark.parametrize("value", ["什么", "哪儿", "几号", "楼下吗"])
def test_question_values_do_not_authorize_withdrawal(value):
    assert _source_match("我的停车位是" + value, "停车位") == "ambiguous"


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["user_id", "turn_id", "idempotency_key"])
async def test_unverified_durable_identity_prevents_deletion(sources, monkeypatch, field):
    store, add = sources
    event_id = await add("a", "我的门牌号是A18。")
    identities = await store.l1.get_raw_event_source_identities([event_id])
    identities[event_id][field] = "different"
    monkeypatch.setattr(
        store.l1, "get_raw_event_source_identities", AsyncMock(return_value=identities)
    )
    with pytest.raises(RuntimeError, match="identity could not be verified"):
        await withdraw_chat_memory(store, user_id="owner", topic="门牌号", before=1800000000)
    assert await store.l1.get_active_event(event_id)


@pytest.mark.asyncio
async def test_archive_selection_requires_every_page_once(monkeypatch, sources):
    from magi.chat.memory_withdrawal import _archived_chat_sources
    from magi.memory.archives.models import ArchivedL1Evidence, ArchiveSearchResult

    store, _ = sources
    rows = [
        ArchivedL1Evidence(
            record_id=str(i),
            layer="l1",
            content="我的停车位是 A1",
            source="chat",
            event_type="UserMessage",
            occurred_at=1,
            archived_at=1,
            evidence_event_ids=[str(i)],
            event={"event_id": str(i)},
        )
        for i in range(101)
    ]
    first = ArchiveSearchResult(items=rows[:100], total=101, offset=0, limit=100)
    last = ArchiveSearchResult(items=rows[100:], total=101, offset=100, limit=100)
    reader = AsyncMock(side_effect=[first, last])
    monkeypatch.setattr(store.archives, "search", reader)
    result = await _archived_chat_sources(store, user_id="owner", topic="停车位", before=2)
    assert [row["event_id"] for row in result] == [str(i) for i in range(101)]
    assert [call.kwargs["offset"] for call in reader.await_args_list] == [0, 100]

    reader.side_effect = [first, last.model_copy(update={"items": rows[:1]})]
    with pytest.raises(RuntimeError, match="inconsistent identity"):
        await _archived_chat_sources(store, user_id="owner", topic="停车位", before=2)


@pytest.mark.asyncio
@pytest.mark.parametrize("topic,content", [
    ("城市", "我的城市是假的"),
    ("城市", "我的城市是上海。"),
    ("locker", "My locker is unknown."),
    ("parking spot", "My parking spot is undecided."),
    ("车位", "我的车位是随便"),
    ("停车位", "停车位换成 H27 了。"),
])
async def test_neither_free_text_nor_an_orphaned_correction_can_authorize_deletion(sources, topic, content):
    store, add = sources
    source = await add("original", content)
    result = await withdraw_chat_memory(store, user_id="owner", topic=topic, before=1800000000)
    assert result.status == "ambiguous" and not result.event_ids
    assert result.review_sources == ((source, 1700000000),)
    assert await store.l1.get_active_event(source)


@pytest.mark.asyncio
async def test_reply_matching_an_assignment_blocks_the_entire_withdrawal(sources):
    store, add = sources
    standalone = await add("mine", "My locker is A-19.")
    reply = await add("reply", "My locker is B-20.", standalone=False)
    result = await withdraw_chat_memory(store, user_id="owner", topic="locker", before=1800000000)
    assert result.status == "ambiguous" and not result.event_ids
    for source in (standalone, reply):
        assert await store.l1.get_active_event(source)


@pytest.mark.asyncio
@pytest.mark.parametrize("time_of_change", [1500000000, 1700000000])
async def test_unbound_correction_requires_an_earlier_owner(sources, time_of_change):
    store, add = sources
    orphan = await add("old", "车位换成 E9。", timestamp=time_of_change)
    current = await add("current", "我的车位是A4。")
    result = await withdraw_chat_memory(store, user_id="owner", topic="车位", before=1800000000)
    assert result.status == "ambiguous"
    for source in (orphan, current):
        assert await store.l1.get_active_event(source)


@pytest.mark.asyncio
async def test_english_identifier_with_an_explicit_owner_can_be_withdrawn(sources):
    store, add = sources
    old = await add("owner", "Please remember that my parking spot is B27.", timestamp=1600000000)
    new = await add("update", "My parking spot is now D-16.")
    result = await withdraw_chat_memory(store, user_id="owner", topic="parking spot", before=1800000000)
    assert result.status == "withdrawn" and set(result.event_ids) == {old, new}
    assert not await store.l1.get_active_events([old, new])
