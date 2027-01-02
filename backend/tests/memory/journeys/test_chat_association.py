"""Synthetic original chats through the user-partitioned sqlite-vec index."""

from _shared.stored_chat_turns import overwrite_stored_turn, seed_historical_turn
import asyncio
from dataclasses import replace
from datetime import datetime
from functools import partial
import math
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiosqlite
import pytest

from _shared.memory_stores import build_memory_store
from _shared.capability_tools import invoke_tool
from magi.chat.projector import ChatProjector
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.previous_exchange import owns_exchange, verified_original
from magi.personality.loader import PersonalityConfig
from magi_plugin_sdk.storage_models.chat import ChatMessageRecord, ChatSessionRecord, ChatTurnRecord
from magi.config.models import LocalEmbeddingSettings
from magi.context import ContextAssemblyService, PromptContextAssembler, PromptContextRenderer
from magi.context.contracts import ChatAssociationRequest
from magi.context.retrieval import ContextRetrievalService
from magi.memory.chat_association import PreviousExchange, related_user_quotes
from magi.memory.chat_turn_links import ChatTurnLink
from magi.memory.embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from magi.memory.embedding.local_embedding_manager import LocalEmbeddingManager
from magi.memory.event_translation import translate
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.l1.embeddings.common import EMBEDDING_TEXT_BUILDER_VERSION
from magi.memory.source_event_governance import tombstone_source_event_ids
from magi.memory.unified_store import MemoryStoreTuning

_FIRST = "我周六去北门修相机。"
_LATER = "改到周日了，报价也已确认。"
_RIVAL = "北门的相机店还在装修。"
_QUERY = "刚路过北门那家修相机的店。"


def _vector(score):
    return [score, math.sqrt(1.0 - score * score)]


@pytest.fixture
async def memory(tmp_path, monkeypatch):
    service = MemoryEmbeddingService(None)
    scores = {_FIRST: 0.9, _LATER: 0.89, _RIVAL: 0.87, _QUERY: 1.0}
    manager = SimpleNamespace(
        model_name="test", model_identity="local-test", is_loaded=True,
        embed_history_query=AsyncMock(return_value=[1.0, 0.0]),
        embed_batch=AsyncMock(side_effect=lambda texts: [_vector(scores.get(t, 0.72)) for t in texts]),
    )
    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    monkeypatch.setattr(service, "_get_local_manager", lambda: manager)
    profile = service.profile_from_result(
        EmbeddingResult("test", 2, [1.0, 0.0], model_identity="local-test"),
        text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
    )
    monkeypatch.setattr(service, "get_active_profile", AsyncMock(return_value=profile))
    monkeypatch.setattr(service, "embed_text", AsyncMock(side_effect=AssertionError("Generic query encoder invoked")))
    store = build_memory_store(
        persist_dir=str(tmp_path / "memory"), l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"), enable_l0=False, enable_l2=False, enable_l3=False,
        enable_l4=False, tuning=MemoryStoreTuning(async_embeddings=False), embedding_service=service,
    )
    await store.initialize(start_workers=False)
    try:
        yield store
    finally:
        await store.shutdown()


async def _turn(store, turn, text, *, owner="u", private=False, reply="不可靠的助手假设。"):
    bus = AsyncMock()
    projector = ChatProjector(event_bus=bus)
    for offset, (project, content) in enumerate((
        (projector.project_user_message, text), (projector.project_assistant_message, reply),
    )):
        await project(
            user_id=owner, session_id="old", turn_id=str(turn), message_id=f"m-{turn}-{offset}",
            created_at_ms=(10 * turn + offset) * 1000, content=content,
            **({"standalone_text": True} if offset == 0 else {}),
        )
        row = translate(bus.publish.await_args.args[0])
        if private and not offset:
            row = replace(row, metadata_json={"exclude_from_llm": True})
        await store.ingest_event(row)
        if not offset:
            user_event_id = row.event_id
    return user_event_id


async def _read(store, *, query=_QUERY, exclude=("new",)):
    association = await related_user_quotes(store, user_id="u", query=query, excluded_turn_ids=frozenset(exclude))
    return list(association.quotes) if association else []


async def test_one_local_query_one_user_partition_one_authorized_pair(memory, monkeypatch):
    await _turn(memory, 1, _FIRST)
    await _turn(memory, 2, _LATER)
    await _turn(memory, 3, _QUERY)
    await _turn(memory, 4, _RIVAL, owner="someone-else")
    assert await _read(memory) == []
    assert await memory.store_chat_turn_links(
        user_id="u", session_id="old", links=[ChatTurnLink("2", "1", "continues")],
    ) == 1
    index = memory.l1._vector_index
    reader = AsyncMock(wraps=index.search)
    monkeypatch.setattr(index, "search", reader)
    service = memory.l1._embedding_service
    manager = service._get_local_manager()
    manager.embed_history_query.reset_mock()
    manager.embed_batch.reset_mock()
    assert await _read(memory) == [_FIRST, _LATER]
    manager.embed_history_query.assert_awaited_once_with(_QUERY)
    manager.embed_batch.assert_not_awaited()
    service.embed_text.assert_not_awaited()
    assert reader.await_count == 1
    assert reader.await_args.kwargs["partition_value"] == "u" and reader.await_args.kwargs["limit"] == 24
    assert await _read(memory, exclude=("2",)) == []
    await _turn(memory, 5, _RIVAL)
    assert await _read(memory) == []


@pytest.mark.parametrize("case", ["weak", "private", "current", "echo", "scope", "withdrawn", "corrected"])
async def test_unusable_seeds_never_reach_a_quote(memory, case):
    text = {"weak": "我换了彩色的背带。", "echo": _QUERY}.get(case, _FIRST)
    event_id = await _turn(memory, 1, text, private=case == "private")
    if case in {"withdrawn", "corrected"}:
        async with aiosqlite.connect(memory.memory_db_path) as db:
            if case == "withdrawn":
                await tombstone_source_event_ids(db, event_ids=[event_id], reason="test", created_at=30)
            else:
                await db.execute("""INSERT INTO memory_corrections(
                    correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
                    correction_kind,before_json,source_event_id,created_at
                ) VALUES('fix','req','u','assertion','target','slot','fp','record_error','{}','new',1)""")
                await db.execute("""INSERT INTO memory_correction_evidence_events(
                    correction_id,event_id,target_kind,created_at) VALUES('fix',?,'assertion',1)""", (event_id,))
            await db.commit()
    scope = RetainedSourceScope(("test",), lambda row: case != "scope")
    with bind_retained_scope(scope):
        assert await _read(memory, exclude=("1",) if case == "current" else ("new",)) == []


async def test_unavailable_or_rebuilding_index_never_encodes(memory, monkeypatch):
    await _turn(memory, 1, _FIRST)
    assert await _read(memory) == [_FIRST]
    service = memory.l1._embedding_service
    query = service._get_local_manager().embed_history_query
    query.reset_mock()
    async with memory.l1._vector_index.rebuild_session():
        assert await _read(memory) == []
    assert await _read(memory, query="嗯嗯") == []
    monkeypatch.setattr(service, "_is_local_mode", lambda: False)
    assert await _read(memory) == []
    monkeypatch.setattr(memory.l1, "_vectors_enabled", lambda: False)
    assert await _read(memory) == []
    query.assert_not_awaited()
    service.embed_text.assert_not_awaited()


async def test_cold_encoder_warms_once_without_retaining_or_encoding_the_first_query(monkeypatch):
    manager = LocalEmbeddingManager(LocalEmbeddingSettings())
    service = MemoryEmbeddingService(None)
    monkeypatch.setattr(service, "_is_local_mode", lambda: True)
    monkeypatch.setattr(service, "_get_local_manager", lambda: manager)
    ready = asyncio.Event()

    async def load():
        await ready.wait()
        manager._session = object()

    manager._ensure_loaded = AsyncMock(side_effect=load)
    manager._encode_sync = Mock()
    assert not service.local_query_ready()
    assert not service.local_query_ready()
    ready.set()
    await manager._warmup_task
    assert service.local_query_ready()
    manager._ensure_loaded.assert_awaited_once_with()
    manager._encode_sync.assert_not_called()
    manager._session = None
    await manager.shutdown()


@pytest.mark.skipif(
    Path(os.environ.get("MAGI_EVAL_LOCAL_EMBEDDING_DIR", "")).name != "bge-small-zh-v1.5"
    or os.environ.get("MAGI_EVAL_EMBEDDING_VARIANT") != "fp16",
    reason="Requires the opt-in local BGE Chinese fp16 embedding fixture",
)
async def test_local_bge_chat_reference(tmp_path, monkeypatch):
    """Exercise installed local assets against an isolated synthetic cross-session corpus."""
    from test_passive_recall import configure_local_models

    options, _ = configure_local_models(monkeypatch)
    memory = build_memory_store(
        persist_dir=str(tmp_path / "memory"), l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"), enable_l0=False, enable_l2=False, enable_l3=False,
        enable_l4=False, **options,
    )
    await memory.initialize(start_workers=False)
    try:
        statements = [
            "我和小陆约了周六下午三点在北门碰面，修相机的报价也还在等他确认。",
            "小陆刚说改到周日下午四点，地点还是北门。修相机的报价他已经确认了，这件事不用再跟进。",
            "第一次去京都鸭川边我看到大家都等距离坐着。",
            "我在京都买了新相机，先去鸭川试拍。",
            "我上次给茶壶挑的是孔雀蓝的釉色。",
            "给茶杯选了橙色的釉。",
            "我约了小陆在南门修自行车。",
        ]
        for index, text in enumerate(statements, start=1):
            await _turn(memory, index, text)
        assert await memory.store_chat_turn_links(
            user_id="u", session_id="old", links=[ChatTurnLink("2", "1", "continues")],
        ) == 1
        service = ContextAssemblyService(
            agent_id="u", agent_type="chat", prompt_context_assembler=PromptContextAssembler(),
            prompt_context_renderer=PromptContextRenderer(),
            retrieval_memory_provider=ContextRetrievalService(memory).build_retrieved_memory_payload,
        )
        pin = AsyncMock(return_value=True)
        for query, expected in (
            ("刚在北门碰见小陆，又聊了会儿修相机的事。", statements[:2]),
            ("我又给茶壶挑了孔雀蓝的釉。", [statements[4]]),
            ("帮我看下明天上海会不会下雨", []),
            ("刚遇到小陆了。", []),
            ("我在鸭川畔拍了很多新人。", []),
        ):
            package = await service.build_prompt_package(
                user_id="u", session_id="new", user_message=query, task_category="general",
                chat_association=ChatAssociationRequest(frozenset({"current"}), pin),
            )
            assert package.prompt_context.self_memory.retrieval_memory.related_user_quotes == expected
            assert all(text in package.working_context and text not in package.system_prompt for text in expected)
            assert "不可靠的助手假设" not in package.working_context
            verify = package.prompt_context.self_memory.before_dispatch
            if expected:
                assert verify is not None
                await verify()
            else:
                assert verify is None
        assert pin.await_count == 2
    finally:
        await memory.shutdown()
        await options["embedding_service"]._get_local_manager().shutdown()


@pytest.mark.parametrize("change", [
    "delete", "correct", "replace", "privacy", "scope", "storage_failure", "clear", "linked_delete", "linked_correct",
])
async def test_dispatch_rechecks_already_rendered_originals_after_queue(memory, monkeypatch, change):
    from magi.memory.clear_generation import advance_memory_clear_generation

    event_id = await _turn(memory, 1, _FIRST)
    if change.startswith("linked_"):
        event_id = await _turn(memory, 2, _LATER)
        assert await memory.store_chat_turn_links(
            user_id="u", session_id="old", links=[ChatTurnLink("2", "1", "continues")],
        ) == 1
    source_scope = {"allowed": True}
    with bind_retained_scope(RetainedSourceScope(("old",), lambda row: source_scope["allowed"])):
        reference = await related_user_quotes(memory, user_id="u", query=_QUERY, excluded_turn_ids=frozenset({"new"}))
    assert reference is not None and _FIRST in reference.quotes
    manager = memory.l1._embedding_service._get_local_manager()
    await reference.before_dispatch()
    if change.endswith("delete"):
        row = await memory.l1.get_event(event_id)
        await memory.forget_chat_message_source(
            user_id="u", session_id="old", turn_id=row["turn_id"], message_id=row["source_item_id"],
            source="chat", event_type=row["event_type"],
        )
    elif change.endswith("correct"):
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await db.execute("""INSERT INTO memory_corrections(
                correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
                correction_kind,before_json,source_event_id,created_at
            ) VALUES('fix','req','u','assertion','target','slot','fp','record_error','{}','new',1)""")
            await db.execute("""INSERT INTO memory_correction_evidence_events(
                correction_id,event_id,target_kind,created_at) VALUES('fix',?,'assertion',1)""", (event_id,))
            await db.commit()
    elif change == "clear":
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await advance_memory_clear_generation(db)
            await db.commit()
    elif change == "scope":
        source_scope["allowed"] = False
    elif change == "storage_failure":
        monkeypatch.setattr(memory.l1, "fetch_events", AsyncMock(side_effect=OSError(_FIRST)))
    else:
        original = await memory.l1.get_event(event_id)
        if change == "replace":
            original["content"] = "现在换了个地方。"
        elif change == "privacy":
            original["metadata_json"] = {"exclude_from_llm": True}
        monkeypatch.setattr(memory.l1, "fetch_events", AsyncMock(return_value=[original]))
    with pytest.raises(RuntimeError, match="Chat reference authorization") as failed:
        await reference.before_dispatch()
    assert _FIRST not in str(failed.value)
    manager.embed_history_query.assert_awaited_once_with(_QUERY)


@pytest.fixture
async def stored_chat(tmp_path, ensure_db_schema):
    path = tmp_path / "chat.db"
    ensure_db_schema("chat", path)
    chat = SqliteChatRepository(db_path=str(path))
    await chat.upsert_session(ChatSessionRecord(
        session_id="old", user_id="u", title="Old", title_overridden=False, summary="",
        created_at_ms=1, updated_at_ms=1, last_message_at_ms=None, last_user_message_at_ms=None,
        last_message_preview="", last_user_message_preview="", message_count=0, archived_at_ms=None,
        deleted_at_ms=None,
    ))
    await seed_historical_turn(chat, ChatTurnRecord(
        turn_id="1", session_id="old", user_id="u", status="completed", trace_id=None, response_mode="final_only",
        execution_mode="agent_run", ux_plan_json="{}", created_at_ms=1, updated_at_ms=2, completed_at_ms=2,
        error_text=None,
    ))
    for i, (role, kind, text) in enumerate([
        ("user", "user_text", _FIRST), ("assistant", "assistant_final", "不可靠的助手假设。"),
    ]):
        await chat.append_message(ChatMessageRecord(
            message_id=f"m-1-{i}", turn_id="1", user_id="u", session_id="old", message_kind=kind, role=role,
            content_text=text, payload_json="{}", is_final=True, is_visible=True, sequence_no=i + 1,
            replaces_message_id=None, replaced_by_message_id=None, persona_id="one", created_at_ms=i + 1,
        ))
    return chat


@pytest.fixture
def previous_chat(stored_chat, monkeypatch):
    # Exercise transcript authorization even when a busy runner delays SQLite reads.
    monkeypatch.setattr("magi.context.retrieval._ASSOCIATION_SECONDS", 3.0)
    return stored_chat


async def _with_persona(memory, chat, *, persona_id="one", delivery=True, allow=True, query=_QUERY, excluded=("current",)):
    lookup = ContextRetrievalService(memory, verify_exchange=partial(owns_exchange, chat),
                                     verify_original=partial(verified_original, chat))
    service = ContextAssemblyService(
        agent_id="u", agent_type="chat", prompt_context_assembler=PromptContextAssembler(),
        prompt_context_renderer=PromptContextRenderer(),
        retrieval_memory_provider=lookup.build_retrieved_memory_payload,
        persona_lookup=lambda pid: {"slug": "same-display-name", "persona_id": pid, "config": PersonalityConfig()},
    )
    return await service.build_prompt_package(
        user_id="u", session_id="new", user_message=query, task_category="general", persona_id=persona_id,
        chat_association=ChatAssociationRequest(frozenset(excluded), AsyncMock(return_value=delivery)),
        allow_implicit_memory=allow,
    )


async def test_verified_reply_is_history_only_for_the_persona_that_said_it(memory, previous_chat, monkeypatch):
    await _turn(memory, 1, _FIRST)
    package = await _with_persona(memory, previous_chat)
    ref = package.prompt_context.self_memory
    started_on = datetime.fromtimestamp(10).date().isoformat()
    assert ref.retrieval_memory.previous_exchange == PreviousExchange(started_on, _FIRST, "不可靠的助手假设。")
    assert f'"started_on": "{started_on}"' in package.working_context
    assert not ref.retrieval_memory.related_user_quotes
    assert package.working_context.count(_FIRST) == 1
    assert '"your_reply": "不可靠的助手假设。"' in package.working_context
    assert "不可靠的助手假设" not in package.system_prompt
    await ref.before_dispatch()
    for args in ({"persona_id": "two"}, {"persona_id": None}, {"delivery": False}, {"allow": False}):
        other = await _with_persona(memory, previous_chat, **args)
        assert "不可靠的助手假设" not in other.working_context
        if args.get("persona_id") == "two":
            assert _FIRST not in other.working_context
        assert other.system_prompt == package.system_prompt
    monkeypatch.setattr("magi.chat.task_agent.previous_exchange.get_personality_feature_flags",
                        lambda: SimpleNamespace(state_memory_enabled=False))
    assert "不可靠的助手假设" not in (await _with_persona(memory, previous_chat)).working_context
    with pytest.raises(RuntimeError, match="expired"):
        await ref.before_dispatch()


@pytest.mark.parametrize("change", [
    "hidden", "forgotten", "correction", "persona", "replaced", "stale", "private", "timestamp",
])
async def test_both_sides_of_exchange_must_survive_dispatch(memory, previous_chat, change, monkeypatch):
    await _turn(memory, 1, _FIRST)
    ref = (await _with_persona(memory, previous_chat)).prompt_context.self_memory
    assert ref.retrieval_memory.previous_exchange
    if change == "forgotten":
        await memory.forget_chat_message_source(
            user_id="u", session_id="old", turn_id="1", message_id="m-1-1",
            source="chat", event_type="AIResponse",
        )
    elif change == "hidden":
        await previous_chat.hide_message(session_id="old", message_id="m-1-1")
    elif change in {"correction", "private", "timestamp"}:
        fetch = memory.l1.fetch_events

        async def changed(*args, **kwargs):
            rows = await fetch(*args, **kwargs)
            for row in rows:
                if row["author_type"] == "assistant":
                    if change == "private":
                        row["metadata_json"] = {"exclude_from_llm": True}
                    elif change == "timestamp":
                        row["timestamp"] += 10
                    else:
                        row["correction_status"] = "corrected"
            return rows

        monkeypatch.setattr(memory.l1, "fetch_events", changed)
    else:
        rows = await previous_chat.list_messages_for_turn(turn_id="1")
        if change == "persona":
            rows[-1].persona_id = "different"
        elif change == "replaced":
            rows[-1].replaced_by_message_id = "superseding"
        else:
            rows[-1].content_text = "An edited message"
        monkeypatch.setattr(previous_chat, "load_completed_transcripts", AsyncMock(return_value={"1": rows}))
    with pytest.raises(RuntimeError, match="expired"):
        await ref.before_dispatch()
    rebuilt = await _with_persona(memory, previous_chat)
    if change == "timestamp":
        # A new prompt may cite the corrected time after a fresh read.
        assert rebuilt.prompt_context.self_memory.retrieval_memory.previous_exchange
        await rebuilt.prompt_context.self_memory.before_dispatch()
    else:
        assert "不可靠的助手假设" not in rebuilt.working_context


async def test_weaker_match_requires_independent_details_and_an_unambiguous_turn(memory, previous_chat, monkeypatch):
    from magi.memory.chat_association import _corroborated

    await _turn(memory, 1, _FIRST)
    rows = await memory.l1.local_chat_candidates(query=_QUERY, user_id="u")
    rows[0]["cosine"] = 0.70
    monkeypatch.setattr(memory.l1, "local_chat_candidates", AsyncMock(return_value=rows))
    assert not _corroborated("今天的电影院", "今天去电影院")
    assert not _corroborated("Water pump", "The water pump stopped")
    assert not _corroborated("Museum display features camera models from Kyoto", "My camera broke in Kyoto")
    assert _corroborated("Camera arrived from Kyoto", "My camera broke in Kyoto")
    assert not _corroborated("Camera arrived from Kyoto", "My camera broke in Kyoto", ("Kyoto camera shop",))
    assert _corroborated(_QUERY, _FIRST)
    assert await _read(memory) == []
    assert (await _with_persona(memory, previous_chat)).prompt_context.self_memory.retrieval_memory.previous_exchange
    miss = await _with_persona(memory, previous_chat, query="今天在北门吃饭。")
    assert miss.prompt_context.self_memory.before_dispatch is None
    rows.append(dict(rows[0], turn_id="different", cosine=0.67))
    ambiguous = await _with_persona(memory, previous_chat)
    assert ambiguous.prompt_context.self_memory.before_dispatch is None


async def test_exchange_cannot_displace_a_linked_update(memory, previous_chat):
    await _turn(memory, 1, _FIRST)
    reference = (await _with_persona(memory, previous_chat)).prompt_context.self_memory
    assert reference.retrieval_memory.previous_exchange
    await _continue_chat(memory, previous_chat, 2, _LATER, "还没确认。")
    await previous_chat.hide_message(session_id="old", message_id="m-2-1")
    assert await memory.store_chat_turn_links(
        user_id="u", session_id="old", links=[ChatTurnLink("2", "1", "continues")],
    ) == 1
    with pytest.raises(RuntimeError, match="expired"):
        await reference.before_dispatch()
    new = (await _with_persona(memory, previous_chat)).prompt_context.self_memory.retrieval_memory
    assert not new.previous_exchange and new.related_user_quotes == [_FIRST, _LATER]


@pytest.mark.parametrize("change", ["hide", "new_persona", "new_link"])
async def test_user_quote_requires_the_original_recipient_and_current_context(memory, previous_chat, change):
    await _turn(memory, 1, _FIRST)
    await previous_chat.hide_message(session_id="old", message_id="m-1-1")
    reference = (await _with_persona(memory, previous_chat)).prompt_context.self_memory
    assert reference.retrieval_memory.related_user_quotes == [_FIRST]
    assert not reference.retrieval_memory.previous_exchange
    await reference.before_dispatch()
    assert _FIRST not in (await _with_persona(memory, previous_chat, persona_id="two")).working_context
    if change == "hide":
        await previous_chat.hide_message(session_id="old", message_id="m-1-0")
    elif change == "new_persona":
        rows = await previous_chat.list_messages_for_turn(turn_id="1")
        rows[0].persona_id = "another"
        previous_chat.load_completed_transcripts = AsyncMock(return_value={"1": rows})
    else:
        await _continue_chat(memory, previous_chat, 2, _LATER, "还没确认。")
        assert await memory.store_chat_turn_links(
            user_id="u", session_id="old", links=[ChatTurnLink("2", "1", "continues")],
        ) == 1
    with pytest.raises(RuntimeError, match="expired"):
        await reference.before_dispatch()
    if change != "new_link":
        assert _FIRST not in (await _with_persona(memory, previous_chat)).working_context


async def test_exchange_validates_each_bubble_against_canonical_reply(previous_chat):
    user, bubble = await previous_chat.list_messages_for_turn(turn_id="1")
    first = replace(bubble, message_kind="assistant_rhythm_segment", content_text="First")
    last = replace(first, message_id="last", content_text="Second")
    previous_chat.load_completed_transcripts = AsyncMock(return_value={"1": [user, first, last]})
    source = dict(user_id="u", session_id="old", turn_id="1", source_item_id=user.message_id, content=_FIRST)
    reply = dict(user_id="u", session_id="old", turn_id="1", source_item_id=first.message_id, content="First\nSecond")
    assert await owns_exchange(previous_chat, "one", ((source, reply),))
    original = dict(reply, source="chat", author_type="assistant")
    assert await verified_original(previous_chat, original, "one")
    assert not await verified_original(previous_chat, dict(original, content="First"), "one")
    assert not await verified_original(previous_chat, original, "two")
    last.is_visible = False
    assert not await owns_exchange(previous_chat, "one", ((source, reply),))
    assert not await verified_original(previous_chat, original, "one")


@pytest.mark.skipif(
    Path(os.environ.get("MAGI_EVAL_LOCAL_EMBEDDING_DIR", "")).name != "bge-small-zh-v1.5"
    or os.environ.get("MAGI_EVAL_EMBEDDING_VARIANT") != "fp16",
    reason="Requires the opt-in local BGE Chinese model",
)
async def test_old_owner_note_has_no_conversation_credit(tmp_path, monkeypatch):
    from test_passive_recall import configure_local_models
    from magi.identity import CANONICAL_LOCAL_USER
    from magi.config import get_config
    from magi.memory.manual_entries import ManualEntry, ManualEntryL1Projector, ManualEntryStore, ManualEntryWorkflow
    from magi.memory.manual_entries.source_forgetting import ManualEntrySourceForgetOwner
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use

    from magi.awareness.source_store import SourceStore
    from magi.bootstrap.tool_capabilities import build_tool_capabilities
    from magi.plugins.projections import PluginProjectionService
    from magi.plugins.sources import SourceRegistry
    from magi.core.container import get_container
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.tools.builtin.memory_query_tool import MemoryQueryTool
    from magi.core.tool_context import ToolExecutionContext

    user_id = str(CANONICAL_LOCAL_USER)
    options, retrieval = configure_local_models(monkeypatch)
    memory = build_memory_store(
        persist_dir=str(tmp_path / "memory"), l1_db_path=str(tmp_path / "l1.db"),
        memory_db_path=str(tmp_path / "memory.db"), enable_l0=False, enable_l2=False, enable_l3=False,
        enable_l4=False, **options,
    )
    await memory.initialize(start_workers=False)
    body = "小时候，爸在修车铺忙活，我经常坐在门口那把矮凳上看他修车。"
    store = ManualEntryStore(db_path=memory.memory_db_path)
    memory.register_source_forget_owner("manual_entry", ManualEntrySourceForgetOwner(store=store))
    projector = ManualEntryL1Projector(memory=memory)
    workflow = ManualEntryWorkflow(store=store, projector=projector, memory=memory)
    note = ManualEntry("old", 1720000000, 1720000000, body)
    note_id = projector.event_id_for(note, predecessor_event_id=None)
    verifier = AsyncMock(return_value=True)
    assemble = ContextAssemblyService(
        agent_id="u", agent_type="chat", prompt_context_assembler=PromptContextAssembler(),
        prompt_context_renderer=PromptContextRenderer(),
        retrieval_memory_provider=ContextRetrievalService(memory, verify_exchange=verifier).build_retrieved_memory_payload,
        persona_lookup=lambda pid: {"slug": "same-name", "persona_id": pid, "config": PersonalityConfig()},
    )

    async def prompt(text, persona, allowed=True):
        use = UseContext.capture(owner_id=user_id, sender_ref=user_id, persona_id=persona, purpose="chat",
                                 visibility_scope=OWNER_PRIVATE)
        with bind_use(use):
            return await assemble.build_prompt_package(
                user_id=user_id, session_id="first", user_message=text, task_category="general", persona_id=persona,
                chat_association=ChatAssociationRequest(frozenset({"current"}), AsyncMock(return_value=allowed)),
            )

    try:
        await store.create(note)
        await workflow.project_and_link(entry=note, predecessor_event_id=None)
        cfg = get_config().agent.memory
        question = "我爸今天把修车铺里的东西都收拾完了。"
        monkeypatch.setattr(cfg, "external_memory_use", "query_only")
        ctx = ToolExecutionContext(
            agent_id="journey", env_vars={"user_id": user_id}, capabilities=build_tool_capabilities(),
        )
        with get_container().override_providers(
            unified_memory=memory, hybrid_retrieval_service=HybridRetrievalService(memory, config=retrieval),
            runtime_bootstrap_context=SimpleNamespace(plugins=SimpleNamespace(source_store=SourceStore(tmp_path / "sources.db"))),
            source_registry=SourceRegistry(), plugin_manager=SimpleNamespace(connection_store={}),
            plugin_projection_service=PluginProjectionService(iter_loaded_plugins=tuple),
        ):
            for explicit in (False, True):
                use = UseContext.capture(owner_id=user_id, sender_ref=user_id, persona_id="q", purpose="chat",
                                         visibility_scope=OWNER_PRIVATE, explicit_lookup=explicit)
                with bind_use(use):
                    result = await invoke_tool(MemoryQueryTool(), {"query": "我小时候在店里坐什么？"}, ctx)
                    assert result.success, result.error
                    assert ("矮凳" in str(result.data["recall"]["findings"])) == explicit, result.data
        before = await prompt(question, "q")
        assert body not in before.working_context
        monkeypatch.setattr(cfg, "external_memory_use", "chat_association")
        assert body not in (await prompt(question, "q", False)).working_context
        for unrelated in ["今天我把店铺的库存整理完了。", "我爸今天把店里的东西都收拾完了。"]:
            assert body not in (await prompt(unrelated, "q")).working_context

        async def admitted_note(persona):
            package = await prompt(question, persona)
            ref = package.prompt_context.self_memory
            record = ref.retrieval_memory.owner_record
            assert record is not None and record.memory_ref == note_id
            assert package.system_prompt == before.system_prompt
            assert body in package.working_context and note_id in package.working_context
            assert not ref.retrieval_memory.previous_exchange and not ref.retrieval_memory.related_user_quotes
            assert not ref.persona_journal_entries
            await ref.before_dispatch()
            return ref

        await admitted_note("q")
        ref = await admitted_note("new-identity")
        verifier.assert_not_awaited()
        assert body not in (await prompt("电脑卡住了，代码跑不起来。", "q")).working_context
        monkeypatch.setattr(cfg, "external_memory_use", "query_only")
        with pytest.raises(RuntimeError):
            await ref.before_dispatch()
        assert body not in (await prompt(question, "q")).working_context
        monkeypatch.setattr(cfg, "external_memory_use", "chat_association")
        fresh = await admitted_note("q")
        assert await memory.forget_source_event(note_id)
        with pytest.raises(RuntimeError, match="Owner record authorization expired"):
            await fresh.before_dispatch()
        assert body not in (await prompt(question, "q")).working_context
    finally:
        await memory.shutdown()
        await options["embedding_service"]._get_local_manager().shutdown()


async def _continue_chat(memory, chat, index, text, *bubbles, persona="one", earlier=None, private=False):
    await _turn(memory, index, text, reply="\n".join(bubbles), private=private)
    await seed_historical_turn(chat, ChatTurnRecord(
        turn_id=str(index), session_id="old", user_id="u", status="completed", trace_id=None,
        response_mode="final_only", execution_mode="agent_run", ux_plan_json="{}",
        created_at_ms=index * 10, updated_at_ms=index * 10 + 9, completed_at_ms=index * 10 + 9,
        error_text=None,
    ))
    for n, content in enumerate((text, *bubbles)):
        kind = "assistant_rhythm_segment" if len(bubbles) > 1 else "assistant_final"
        await chat.append_message(ChatMessageRecord(
            message_id=f"m-{index}-{n}", turn_id=str(index), user_id="u", session_id="old",
            message_kind=kind if n else "user_text", role="assistant" if n else "user",
            content_text=content, payload_json="{}", is_final=True, is_visible=True, sequence_no=10 * index + n,
            replaces_message_id=None, replaced_by_message_id=None, persona_id=persona, created_at_ms=10 * index + n,
        ))
    if earlier:
        assert await memory.store_chat_turn_links(
            user_id="u", session_id="old", links=[ChatTurnLink(str(index), str(earlier), "continues")],
        ) == 1


@pytest.mark.parametrize("anchor", [1, 2, 4])
async def test_restore_an_incident_with_real_replies_and_later_feedback(memory, previous_chat, monkeypatch, anchor):
    await _turn(memory, 1, _FIRST)
    await _continue_chat(memory, previous_chat, 2, _LATER, "不急。", "等修好吧。", earlier=1)
    await _continue_chat(memory, previous_chat, 3, "我开心的是师傅还认得我。", "原来是这件事。", earlier=2)
    await _continue_chat(memory, previous_chat, 4, "是啊，和相机没关系。", "我刚才光顾着想相机了。", earlier=3)
    rows = await memory.l1.local_chat_candidates(query=_QUERY, user_id="u")
    assert len(rows) == 4
    for row in rows:
        row["cosine"] = .91 if row["turn_id"] == str(anchor) else .89
    monkeypatch.setattr(memory.l1, "local_chat_candidates", AsyncMock(return_value=rows))

    package = await _with_persona(memory, previous_chat)
    state = package.prompt_context.self_memory
    exchange = state.retrieval_memory.previous_exchange
    assert exchange and exchange.user_statements == (_FIRST, _LATER, "我开心的是师傅还认得我。", "是啊，和相机没关系。")
    assert exchange.following[0].your_reply == "不急。\n等修好吧。"
    assert exchange.following[-1].your_reply == "我刚才光顾着想相机了。"
    assert not state.retrieval_memory.related_user_quotes
    assert not state.retrieval_memory.owner_record
    assert all(package.working_context.count(text) == 1 for text in exchange.user_statements)
    assert exchange.following[-1].your_reply not in package.system_prompt
    await state.before_dispatch()
    for other in [{"persona_id": "two"}, {"excluded": ("3",)}, {"delivery": False}, {"allow": False}]:
        context = await _with_persona(memory, previous_chat, **other)
        assert "原来是这件事。" not in context.working_context
        assert "我刚才光顾着想相机了。" not in context.working_context
    await previous_chat.hide_message(session_id="old", message_id="m-2-2")
    with pytest.raises(RuntimeError, match="expired"):
        await state.before_dispatch()
    assert "我刚才光顾着想相机了。" not in (await _with_persona(memory, previous_chat)).working_context


@pytest.mark.parametrize("obstacle", ["foreign", "withdrawn", "private", "branch", "oversize", "overlong", "sequence", "rival"])
async def test_incomplete_or_ambiguous_incident_cannot_restore_an_assistant_claim(memory, previous_chat, obstacle):
    await _turn(memory, 1, _FIRST)
    await _continue_chat(memory, previous_chat, 2, _LATER, "旧判断", earlier=1)
    ref = (await _with_persona(memory, previous_chat)).prompt_context.self_memory
    assert ref.retrieval_memory.previous_exchange
    await _continue_chat(
        memory, previous_chat, 3, "我开心的是师傅还认得我。", "原来如此。" if obstacle != "oversize" else "回" * 220,
        persona="other" if obstacle == "foreign" else "one", private=obstacle == "private",
        earlier=1 if obstacle == "branch" else 2,
    )
    if obstacle in {"overlong", "oversize"}:
        await _continue_chat(memory, previous_chat, 4, "补" * 215, "有补充", earlier=3)
        if obstacle == "overlong":
            await _continue_chat(memory, previous_chat, 5, "后来见到了。", "见到了。", earlier=4)
    if obstacle == "sequence":
        async with aiosqlite.connect(memory.memory_db_path) as db:
            await db.execute("UPDATE chat_turn_links SET source_seq=source_seq+1")
            await db.commit()
    if obstacle == "rival":
        await _turn(memory, 4, _RIVAL)
    if obstacle == "withdrawn":
        await memory.forget_chat_message_source(
            user_id="u", session_id="old", turn_id="2", message_id="m-2-1", source="chat", event_type="AIResponse",
        )
    with pytest.raises(RuntimeError, match="expired"):
        await ref.before_dispatch()
    package = await _with_persona(memory, previous_chat)
    assert "旧判断" not in package.working_context
    if obstacle != "withdrawn":
        assert not package.prompt_context.self_memory.retrieval_memory.previous_exchange


async def test_journal_checks_both_speakers_in_one_session_read_and_reloads_on_recheck(previous_chat):
    from magi.chat.task_agent.previous_exchange import verified_originals

    store = SimpleNamespace(load_completed_transcripts=AsyncMock(wraps=previous_chat.load_completed_transcripts))
    user = dict(event_id="u1", user_id="u", session_id="old", turn_id="1", source="chat",
                source_item_id="m-1-0", content=_FIRST, author_type="user")
    reply = dict(user, event_id="a1", source_item_id="m-1-1", author_type="assistant", content="不可靠的助手假设。")
    original = await previous_chat.get_turn("1")
    await seed_historical_turn(previous_chat, replace(original, turn_id="2"))
    await previous_chat.append_message(replace(
        await previous_chat.get_message("m-1-0"), turn_id="2", sequence_no=3,
        message_id="m-2-0", content_text=_LATER,
    ))
    later = dict(user, event_id="u2", turn_id="2", source_item_id="m-2-0", content=_LATER)
    batch = [reply, later, user, dict(user, event_id="unused", source="history_import")]
    assert await verified_originals(store, batch, "one") == {"a1", "u1", "u2"}
    store.load_completed_transcripts.assert_awaited_once_with(
        user_id="u", session_id="old", turn_ids=("1", "2"),
    )
    await previous_chat.hide_message(session_id="old", message_id="m-1-1")
    assert await verified_originals(store, batch, "one") == {"u1", "u2"}
    assert store.load_completed_transcripts.await_count == 2
    assert not await verified_originals(store, batch, "two")
    assert not await verified_originals(store, [dict(user, content="wrong")], "one")
    assert not await verified_originals(store, [user, dict(user, content="wrong")], "one")
    assert not await verified_originals(store, [dict(user, user_id="another")], "one")
    store.load_completed_transcripts.return_value = {}
    assert not await verified_originals(store, batch, "one")


async def test_owner_lookup_distinguishes_an_archive_read_from_your_own_reply(memory, previous_chat, monkeypatch):
    from magi.chat.task_agent.previous_exchange import original_participation
    from magi.config import get_config
    from magi.memory.hybrid_retrieval.models import RetrievalQuery
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService
    from magi.memory.retrieval_projection import project_historical_recall
    from magi.memory.tool_context_historical import pack_historical_recall
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use, model_lookup

    cfg = get_config().agent.personality
    monkeypatch.setattr(cfg, "enable_state_memory", True)
    key = await _turn(memory, 1, _FIRST)
    service = HybridRetrievalService(memory)
    use = UseContext.capture(
        owner_id="u", sender_ref="u", persona_id="one", purpose="chat", visibility_scope=OWNER_PRIVATE,
        explicit_lookup=True, chat_receipt=partial(original_participation, previous_chat),
    )
    request = RetrievalQuery(
        query="我去北门修相机那次，你当时怎么回我的？", user_id="u", read_event_id=key, read_reply=True, is_local_llm=True,
    )

    async def read(holder, query=request, restrict=None):
        with bind_use(holder):
            async with model_lookup("u"):
                payload = await service.query(query)
                if restrict:
                    from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope
                    payload = await RetainedSourceScope(("test",), restrict).restrict_verified(
                        payload, memory=memory, request=query,
                    )
                    payload.trace.clear()
                records = project_historical_recall(payload=payload, request=query).findings
                text, _ = pack_historical_recall(
                    {"findings": records, "status": "found"}, max_items=8, max_text_chars=1000, max_encoded_chars=8000,
                )
                return records, text

    items, text = await read(use)
    assert len(items) == 1 and items[0]["statement"] == _FIRST
    reply, = items[0]["conversation_context"]
    assert reply["chat_relation"] == "same_turn_reply" and reply["statement"] == "不可靠的助手假设。"
    assert "verified reply to this message" in text and '"current_persona"' in text
    assert "不可靠的助手假设。" in text
    scoped, _ = await read(use, restrict=lambda row: row["session_id"] == "old")
    assert scoped[0]["conversation_context"] == [reply]
    narrow, suppressed = await read(use, restrict=lambda row: row["author_type"] == "user")
    assert narrow and not narrow[0].get("conversation_context")
    assert reply["statement"] not in suppressed
    other = replace(use, persona_id="two")
    assert not (await read(other))[0]
    assert not (await read(replace(use, chat_receipt=None)))[0]
    history = replace(request, query="找出之前的聊天记录", read_reply=False)
    assert not (await read(replace(other, explicit_lookup=False), history))[0]
    items, text = await read(other, history)
    assert items and '"archive_only"' in text and '"current_persona"' not in text
    with pytest.raises(ValueError, match="specific original"):
        replace(request, read_event_id=None)
    # A hidden message cannot come back as an archive-only fallback.
    await previous_chat.hide_message(session_id="old", message_id="m-1-1")
    for actor in (use, other):
        for question in (request, history):
            _, text = await read(actor, question)
            assert "不可靠的助手假设。" not in text
    await previous_chat.hide_message(session_id="old", message_id="m-1-0")
    assert not (await read(other, history))[0]


async def test_exchange_checks_the_complete_incident_in_one_fresh_read(memory, previous_chat, monkeypatch):
    await _turn(memory, 1, _FIRST)
    await _continue_chat(memory, previous_chat, 2, _LATER, "旧判断", earlier=1)
    read = AsyncMock(wraps=previous_chat.load_completed_transcripts)
    monkeypatch.setattr(previous_chat, "load_completed_transcripts", read)
    reference = (await _with_persona(memory, previous_chat)).prompt_context.self_memory
    assert reference.retrieval_memory.previous_exchange
    read.assert_awaited_once_with(user_id="u", session_id="old", turn_ids=("1", "2"))
    await previous_chat.hide_message(session_id="old", message_id="m-2-1")
    with pytest.raises(RuntimeError, match="expired"):
        await reference.before_dispatch()
    assert read.await_count == 2


@pytest.mark.parametrize("status,superseded_by", [("failed", None), ("completed", "other-turn")])
async def test_transcript_read_filters_turn_and_session_before_returning_any_rows(previous_chat, status, superseded_by):
    read = previous_chat.load_completed_transcripts
    assert await read(user_id="other", session_id="old", turn_ids=("1",)) == {}
    assert await read(user_id="u", session_id="foreign", turn_ids=("1",)) == {}
    assert await read(user_id="u", session_id="old", turn_ids=()) == {}
    rows = await read(user_id="u", session_id="old", turn_ids=("absent", "1", "1"))
    assert [row.message_id for row in rows["1"]] == ["m-1-0", "m-1-1"]
    original = await previous_chat.get_turn("1")
    await overwrite_stored_turn(previous_chat, replace(original, status=status, superseded_by_turn_id=superseded_by))
    assert await read(user_id="u", session_id="old", turn_ids=("1",)) == {}


@pytest.mark.parametrize("removed", ["archived_at_ms", "deleted_at_ms"])
async def test_transcript_receipts_roundtrip_through_the_storage_worker_and_expire(previous_chat, removed):
    from magi.chat.storage.plugin_proxy import ChatStorageProxy
    from magi_plugin_sdk.storage_dispatch import (
        CHAT_REPOSITORY_CONTRACTS, CHAT_REPOSITORY_METHODS, RepositoryDispatcher,
    )
    assert "load_completed_transcripts" in CHAT_REPOSITORY_METHODS["chat"]
    dispatcher = RepositoryDispatcher(
        {"chat": previous_chat}, {"chat": ("load_completed_transcripts",)}, CHAT_REPOSITORY_CONTRACTS,
    )

    async def invoke(request, handler):
        assert request.arguments["turn_ids"] == ["1"]
        return await dispatcher.invoke(request)

    proxy = ChatStorageProxy(SimpleNamespace(invoke_with_host=invoke), "storage", repository="chat", host=Mock())
    rows = await proxy.load_completed_transcripts(user_id="u", session_id="old", turn_ids=("1",))
    assert [m.content_text for m in rows["1"]] == [_FIRST, "不可靠的助手假设。"]
    await previous_chat.upsert_session(ChatSessionRecord(
        session_id="old", user_id="u", title="Old", title_overridden=False, summary="",
        created_at_ms=1, updated_at_ms=2, last_message_at_ms=None, last_user_message_at_ms=None,
        last_message_preview="", last_user_message_preview="", message_count=2,
        archived_at_ms=2 if removed == "archived_at_ms" else None,
        deleted_at_ms=2 if removed == "deleted_at_ms" else None,
    ))
    assert not await proxy.load_completed_transcripts(user_id="u", session_id="old", turn_ids=("1",))


async def test_verification_timeout_omits_every_quoted_message_and_cancels_the_read(memory, stored_chat, monkeypatch):
    from magi.context.retrieval import _ASSOCIATION_SECONDS

    assert _ASSOCIATION_SECONDS == 0.12
    await _turn(memory, 1, _FIRST)
    cancelled = asyncio.Event()

    async def pending(**kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(stored_chat, "load_completed_transcripts", pending)
    package = await asyncio.wait_for(_with_persona(memory, stored_chat), timeout=3)
    assert cancelled.is_set()
    assert _FIRST not in package.working_context and "不可靠的助手假设" not in package.working_context
    state = package.prompt_context.self_memory
    assert not state.retrieval_memory.previous_exchange
    assert not state.retrieval_memory.related_user_quotes
    assert state.retrieval_memory.owner_record is None
    if state.before_dispatch:
        await state.before_dispatch()


@pytest.mark.parametrize("changed", [{"user_id": "other"}, {"session_id": "elsewhere"}, {"turn_id": "different"}])
async def test_exchange_rejects_mixed_identities_before_reading_messages(changed):
    from magi.chat.task_agent.previous_exchange import verified_transcript

    reader = AsyncMock()
    event = {"user_id": "u", "session_id": "s", "turn_id": "t"}
    assert not await verified_transcript(reader, "one", ((event, dict(event, **changed)),))
    reader.load_completed_transcripts.assert_not_awaited()
