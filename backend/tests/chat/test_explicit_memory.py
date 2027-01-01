"""Explicit-memory receipts follow the actual chat source across retries and forgetting."""

from __future__ import annotations

import json
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.chat_handler import chat_context
from magi.agent.task_agents.handlers.contracts import ChatExecutionRequest
from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from magi.agent.task_agents.common import (
    CapabilitySelection,
    ExecutionMode,
    UserMessagePayload,
)
from magi.chat.memory_withdrawal import WithdrawalResult
from magi.chat.projector import ChatProjector
from magi.chat.user_turn_delivery.envelope import UserTurnRuntimeEnvelope
from magi.chat.user_turn_delivery.projection import UserTurnProjection
from magi.config.memory_models import PrivacyFilterSettings
from magi.i18n import t
from magi.chat.task_agent.forget_handler import ForgetHandler
from magi.chat.task_agent.remember_handler import RememberHandler
from magi.chat.task_agent.turn_admission_service import ChatTurnAdmissionService
from magi.events.explicit_memory import explicit_forget_topic
from magi.memory.event_translation import translate
from magi.memory.l2.corrections.models import CorrectionKind
from magi.memory.l2.store import L2CognitionStore
from magi.memory.hybrid_retrieval.models import RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService
from magi.memory.unified_store import MemoryStoreTuning


@pytest.mark.parametrize(
    "text",
    [
        "她说：记住我不吃香菜",
        "假如我说记住我不吃香菜",
        "你记住我不吃香菜了吗？",
        "记住明天提醒我订票",
        "记住我明早八点叫我起床",
        "记住：明天叫醒我。",
        "记住我说的第一句话是什么",
        "记住我明早出发再给我定个闹钟",
        "记住我的车位再删除这段对话。",
        "请记住我不吃香菜",
        "Please remember that my parking spot is B27.",
        "记住我住在上海并帮我订票",
        "Remember my parking spot and remind me tomorrow",
        "记住如果我不吃香菜会怎么样？",
        "记住了吗？",
        "Please remember to call me",
        "Remember when we went shopping?",
        "例如“记住我住北京”",
        "请记住我叫林，然后帮我查机票",
    ],
)
def test_conversational_requests_keep_the_full_agent_loop(text):
    make_request(text, mode=None)


def make_request(text, *, user="owner", mode=ExecutionMode.REMEMBER):
    turn = UserMessagePayload(user_id=user, session_id="session-a", turn_id="turn-a", content=text)
    context = chat_context(turn)
    admission = ChatTurnAdmissionService().resolve(context)
    assert admission.execution_mode == mode
    return ChatExecutionRequest(
        mode=admission.execution_mode,
        admission=admission,
        capabilities=CapabilitySelection(),
        context=context,
    )


class ChatRows:
    def __init__(self, text):
        self.row = SimpleNamespace(
            message_id="message-a",
            created_at_ms=1700000000000,
            session_id="session-a",
            turn_id="turn-a",
            user_id="owner",
            role="user",
            content_text=text,
            is_visible=True,
            is_final=True,
            reply_to_message_id=None,
            replaced_by_message_id=None,
        )

    async def list_messages_for_turn(self, *, turn_id):
        return [self.row] if self.row.turn_id == turn_id else []


@pytest.mark.asyncio
async def test_receipt_requires_a_concrete_subject_and_available_store():
    handler = RememberHandler(None, None)
    unclear = await handler.execute(make_request("记住这件事"))
    assert (await handler.execute(make_request("Remember that."))).response_text == unclear.response_text
    absent = await handler.execute(make_request("记住这件事：我不吃香菜"))
    assert not unclear.message_payload and not absent.message_payload
    assert unclear.response_text != absent.response_text


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "term"), [
    ("请记住我不吃香菜", "香菜"),
    ("Please remember that my parking spot is B27.", "B27"),
])
async def test_conversational_save_remains_searchable_and_gets_a_source_receipt(tmp_path, text, term):
    from memory.journeys.test_chinese_memory_journey import memory_at, wait_for_projection
    from memory.l2.test_llm_service import _FakeAdapter

    make_request(text, mode=None)
    await apply_memory_shared_schema(str(tmp_path / "memory.db"))
    adapter = _FakeAdapter(json.dumps({
        "entities": [], "fact_claims": [], "resolved_refs": [], "remember_refs": ["E1"],
    }))
    memory = memory_at(tmp_path, adapter)
    await memory.initialize()

    async def publish(event):
        result = await memory.ingest_event(translate(event))
        assert result["l2_job_enqueued"]
        return True

    try:
        await ChatProjector(event_bus=SimpleNamespace(publish=publish)).project_user_message(
            user_id="local_user", session_id="source", turn_id="first", message_id="note",
            content=text, standalone_text=True, created_at_ms=int(time.time() * 1000),
        )
        await wait_for_projection(memory, timeout=12, poll_interval=0.05)
        assert len(adapter.calls) == 1
        await memory.shutdown()
        memory = memory_at(tmp_path, adapter)
        await memory.initialize(start_workers=False)
        key = await memory.l1.find_event_id_by_idempotency(
            source="chat", event_type="UserMessage", idempotency_key="note",
        )
        status, changes = await memory.l2.chat_changes.read(event_id=key, subject_id="user:local_user")
        assert status == "ready" and [change.action for change in changes] == ["remember"]
        for query in (term, "memory request"):
            answer = await HybridRetrievalService(memory).query(
                RetrievalQuery(query=query, user_id="local_user", query_mode="exact_fact", is_local_llm=True)
            )
            assert [(row["event_id"], row["content"]) for row in answer.l1_events] == [(key, text)]
        assert await memory.forget_source_events([key], reason="user_request") == 1
        assert not (await memory.l2.chat_changes.read(event_id=key, subject_id="user:local_user"))[1]
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text,term,local_only",
    [
        ("请记住这件事：我不吃香菜", "香菜", False),
        ("Please remember this: my parking spot is B27.", "parking", False),
        ("Remember this: my brand is Stone and Pine.", "Pine", False),
        ("Remember my portal is https://private.invalid/visit", "portal", True),
    ],
)
async def test_chat_receipt_cross_session_read_and_retraction(
    tmp_path, monkeypatch, text, term, local_only
):
    monkeypatch.setattr(
        "magi.chat.task_agent.remember_handler.is_active_chat_llm_local", lambda: False
    )
    settings = PrivacyFilterSettings(enabled=True, blocked_domain_patterns=["private.invalid"])
    monkeypatch.setattr(
        "magi.memory.privacy_filter.resolve_privacy_filter_settings", lambda value=None: settings
    )
    db_path = str(tmp_path / "memory.db")
    l1_path = str(tmp_path / "events.db")
    await apply_memory_shared_schema(db_path)

    async def open_store():
        store = build_memory_store(
            persist_dir=str(tmp_path),
            l1_db_path=l1_path,
            memory_db_path=db_path,
            enable_l0=False,
            enable_l2=False,
            enable_l3=False,
            enable_l4=False,
            tuning=MemoryStoreTuning(enable_l1_vectors=False, async_embeddings=False),
        )
        await store.initialize()
        return store

    chat = ChatRows(text)
    memory = await open_store()

    class Bus:
        async def publish(self, event):
            await memory.ingest_event(translate(event))
            return True

    async def project():
        await ChatProjector(event_bus=Bus()).project_user_message(
            standalone_text=True,
            message_id="message-a",
            user_id="owner",
            session_id="session-a",
            turn_id="turn-a",
            created_at_ms=1700000000000,
            content=text,
        )

    try:
        await project()
        handler = RememberHandler(chat, memory)
        result = await handler.execute(make_request(text))
        assert result.response_text == t(
            "chat.remember.local_only" if local_only else "chat.remember.saved"
        )
        assert text not in str((result.response_text, result.message_payload))
        event_id = result.message_payload["recalled_memories"][0]["record_ref"]["id"]
        assert not (await handler.execute(make_request(text, user="other"))).message_payload
        chat.row.is_visible = False
        assert not (await handler.execute(make_request(text))).message_payload
        chat.row.is_visible = True
        await memory.shutdown()
        memory = await open_store()
        handler = RememberHandler(chat, memory)
        await project()
        assert (await handler.execute(make_request(text))).message_payload == result.message_payload
        assert await memory.l1.count_events(user_id="owner", event_type="UserMessage") == 1

        # Index repair preserves the request hint independently of the original wording.
        with sqlite3.connect(l1_path) as db:
            db.execute("DELETE FROM l1_events_fts WHERE event_id=?", (event_id,))
        assert await memory.l1.backfill_fts() == 1

        retrieval = HybridRetrievalService(memory)
        for query in (term, "memory request"):
            answer = await retrieval.query(
                RetrievalQuery(
                    query=query, user_id="owner", query_mode="exact_fact", is_local_llm=True
                )
            )
            assert [(item["event_id"], item["content"]) for item in answer.l1_events] == [
                (event_id, text)
            ]
        if local_only:
            cloud = await retrieval.query(
                RetrievalQuery(
                    query=term,
                    user_id="owner",
                    read_event_id=event_id,
                    is_local_llm=False,
                )
            )
            assert not cloud.l1_events
        other = await retrieval.query(
            RetrievalQuery(query="memory request", user_id="other")
        )
        assert not other.l1_events
        cognition = L2CognitionStore(db_path=db_path)
        await cognition.initialize()
        now = time.time()
        assertion_id = await cognition.upsert_assertion_candidate(
            {
                "entity_id": "user:owner",
                "entity_type": "user",
                "trait_family": "preference_profile",
                "trait_name": "saved_preference",
                "trait_value": text,
                "evidence_events": [event_id],
                "confidence_score": 0.9,
                "volatility_index": 0.1,
                "source_domain": "conversation",
                "inference_depth": "explicit",
                "validation_state": "stable",
                "first_inferred_at": now,
                "last_validated_at": now,
                "temporal_scope": "persistent",
            }
        )
        assert await cognition.apply_assertion_correction(
            assertion_id=assertion_id,
            request_id="wrong-memory",
            actor_id="user:owner",
            correction_kind=CorrectionKind.RECORD_ERROR,
        )
        await memory.shutdown()
        memory = await open_store()
        handler = RememberHandler(chat, memory)
        retrieval = HybridRetrievalService(memory)
        assert not (await handler.execute(make_request(text))).message_payload
        assert not (
            await retrieval.query(
                RetrievalQuery(
                    query="memory request",
                    query_mode="exact_fact",
                    user_id="owner",
                )
            )
        ).l1_events

        await memory.forget_chat_message_source(
            user_id="owner",
            session_id="session-a",
            turn_id="turn-a",
            message_id="message-a",
            source="chat",
            event_type="UserMessage",
        )
        await project()
        assert not (await handler.execute(make_request(text))).message_payload
        assert not (await retrieval.query(RetrievalQuery(query=term, user_id="owner"))).l1_events
    finally:
        await memory.shutdown()


@pytest.mark.parametrize(("text", "topic"), [
    ("忘记我的停车位", "停车位"),
    ("请忘记我的停车位信息，把这条记忆撤回。", "停车位"),
    ("Please forget my parking spot.", "parking spot"),
    ("不要忘记我的停车位", None),
    ("她说“忘记我的停车位”", None),
    ("忘记我的停车位了吗？", None),
    ("忘记我的停车位，然后记住我的地址", None),
    ("Forget my parking spot and my address", None),
    ("Forget my parking spot unless I need it later", None),
])
def test_forget_only_admits_a_direct_single_topic(text, topic):
    assert explicit_forget_topic(text) == topic
    make_request(text, mode=ExecutionMode.FORGET if topic else None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "ids", "expected"), [
    ("withdrawn", ("old", "current"), "withdrawn"),
    ("withdrawn", (), "unconfirmed"),
    ("not_found", (), "not_found"),
    ("ambiguous", (), "ambiguous"),
    ("failed", (), "unconfirmed"),
])
async def test_forget_receipt_follows_the_completed_operation(monkeypatch, status, ids, expected):
    text = "忘记我的停车位"
    service = AsyncMock()
    if status == "failed":
        service.side_effect = RuntimeError("Withdrawal failed")
    else:
        service.return_value = WithdrawalResult(status, ids)
    monkeypatch.setattr("magi.chat.task_agent.forget_handler.withdraw_chat_memory", service)
    memory = object()
    request = make_request(text, mode=ExecutionMode.FORGET)
    result = await ForgetHandler(ChatRows(text), memory).execute(request)
    service.assert_awaited_once_with(memory, user_id="owner", topic="停车位", before=1700000000)
    assert result.response_text == t(f"chat.forget.{expected}", count=len(ids))
    assert not result.message_payload


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["hidden", "other_user", "replaced", "changed", "unfinalized", "reply", "duplicate", "different_payload"])
async def test_forget_requires_the_unchanged_committed_user_command(monkeypatch, reason):
    text = "忘记我的停车位"
    chat = ChatRows(text)
    request = make_request(text, mode=ExecutionMode.FORGET)
    if reason == "unfinalized":
        chat.row.is_final = False
    elif reason == "reply":
        chat.row.reply_to_message_id = "an-earlier-message"
    elif reason == "duplicate":
        chat.list_messages_for_turn = AsyncMock(return_value=[chat.row, chat.row])
    elif reason == "hidden":
        chat.row.is_visible = False
    elif reason == "other_user":
        chat.row.user_id = "other"
    elif reason == "replaced":
        chat.row.replaced_by_message_id = "new"
    elif reason == "changed":
        chat.row.content_text = "我的车停几号位？"
    else:
        request.context.latest_payload.content = "忘记我的地址"
    service = AsyncMock()
    monkeypatch.setattr("magi.chat.task_agent.forget_handler.withdraw_chat_memory", service)
    result = await ForgetHandler(chat, object()).execute(request)
    service.assert_not_awaited()
    assert result.response_text == t("chat.forget.unconfirmed")


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [
    ("source", "external-channel"),
    ("reply_to_message_id", "previous-message"),
    ("run_disposition", "follow_up"),
    ("personal_task_id", "task-1"),
    ("reply_feedback_scope", "user"),
    ("record_selection", {"include_chat": True, "sources": []}),
])
async def test_a_scoped_message_cannot_authorize_a_whole_topic_withdrawal(monkeypatch, field, value):
    text = "忘记我的停车位"
    request = make_request(text, mode=ExecutionMode.FORGET)
    updated = UserMessagePayload.from_dict(
        {**request.context.user_payload.to_dict(), field: value}, fallback_user_id="",
    )
    request.context.latest_payload = updated
    service = AsyncMock()
    monkeypatch.setattr("magi.chat.task_agent.forget_handler.withdraw_chat_memory", service)
    await ForgetHandler(ChatRows(text), object()).execute(request)
    service.assert_not_awaited()
    assert ChatTurnAdmissionService().resolve(request.context).execution_mode is not ExecutionMode.FORGET


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [
    ("reply_to_message_id", "previous"),
    ("source", "external-channel"),
    ("metadata", {"record_selection": {"include_chat": True, "sources": []}}),
    ("metadata", {"run_disposition": "follow_up"}),
])
async def test_delivery_replay_does_not_mark_scoped_input_as_a_save(field, value):
    envelope = UserTurnRuntimeEnvelope.model_validate({
        "source": "api", "session_id": "session-a", "user_id": "owner", "turn_id": "turn-a",
        "message": "记住我不吃香菜", "metadata": {}, "attachments": [], "runtime_namespace": "test", field: value,
    })
    projection = UserTurnProjection(envelope, "msg", 1000)
    bus = SimpleNamespace(publish=AsyncMock(return_value=True))
    await projection.publish(ChatProjector(event_bus=bus))
    event = translate(bus.publish.await_args.args[0])
    assert not (event.metadata_json or {}).get("explicit_memory")
    assert not (event.metadata_json or {}).get("standalone_owner_turn")
