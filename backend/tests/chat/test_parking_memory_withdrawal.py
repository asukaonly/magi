"""Withdraw a corrected chat fact through the registered handler and reopen the stores."""

from dataclasses import asdict
import json
import time
from types import SimpleNamespace

import pytest

from _shared.chat_inputs import accept_chat_input
from _shared.memory_schema import apply_memory_shared_schema
from _shared.memory_stores import build_memory_store
from _shared.user_projections import build_user_projection_repositories
from magi.agent.task_agents.common import ExecutionMode, IncomingFactKind, UserMessagePayload
from magi.agent.task_agents.handlers import ChatRuntimeContext
from magi.chat.projector import ChatProjector
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.chat_task_agent import ChatTaskAgent
from magi.i18n import language_context, t
from magi.memory.event_translation import translate
from magi.memory.hybrid_retrieval.models import RetrievalQuery
from magi.memory.hybrid_retrieval.service import HybridRetrievalService


@pytest.mark.asyncio
@pytest.mark.parametrize("manual", [False, True], ids=["withdraw", "review"])
@pytest.mark.usefixtures("bound_chat_reader")
async def test_forget_parking_spot_withdraws_both_or_links_the_sources_for_review(
    tmp_path, ensure_db_schema, manual
):
    shared_db = str(tmp_path / "memory.db")
    chat_db = tmp_path / "chat.db"
    await apply_memory_shared_schema(shared_db)
    ensure_db_schema("chat", chat_db)
    chat = SqliteChatRepository(db_path=str(chat_db))
    user = "owner"
    now_ms = int(time.time() * 1000)

    async def open_memory():
        store = build_memory_store(
            persist_dir=str(tmp_path), memory_db_path=shared_db, l1_db_path=str(tmp_path / "l1.db")
        )
        await store.initialize(start_workers=False)
        return store

    memory = await open_memory()
    try:

        async def publish(event):
            await memory.ingest_event(translate(event))
            return True

        projector = ChatProjector(event_bus=SimpleNamespace(publish=publish))

        async def add_turn(session, turn, text, offset):
            message = (await accept_chat_input(chat,
                user_id=user,
                session_id=session,
                turn_id=turn,
                message_text=text,
                created_at_ms=now_ms + offset,
            )).message
            await projector.project_user_message(
                standalone_text=True,
                user_id=user,
                session_id=session,
                turn_id=turn,
                message_id=message.message_id,
                content=text,
                created_at_ms=message.created_at_ms,
            )
            return await memory.l1.find_event_id_by_idempotency(
                source="chat", event_type="UserMessage", idempotency_key=message.message_id
            )

        original = await add_turn("first", "save", "记住，我的停车位是 B27。", -3000)
        correction = await add_turn("second", "change", "停车位换成 D16 了。", -2000)
        other = await add_turn("second", "unrelated", "我的储物柜是 F42。", -1000)
        assert original and correction and other
        await add_turn("recall", "repeat", "我的车停几号位？", -900)
        await projector.project_assistant_message(
            user_id=user,
            session_id="recall",
            turn_id="repeat",
            message_id="previous-answer",
            content="你后来换到了 D16，之前是 B27。",
            created_at_ms=now_ms - 800,
        )
        if manual:
            mixed = await add_turn("first", "mixed", "我的停车位是X82，储物柜是E44。", -400)
        command = "忘记我的停车位"
        await add_turn("third", "withdraw", command, 0)
        context = ChatRuntimeContext(
            agent_id=user,
            agent_type="chat",
            runtime_key=f"chat:{user}",
            user_id=user,
            session_id="third",
            history=[],
            conversation_history=[],
            latest_fact=None,
            recent_facts=[],
            batch_facts=[],
            latest_user_message=command,
            incoming_fact_kind=IncomingFactKind.USER_MESSAGE,
            latest_payload=UserMessagePayload(
                user_id=user, session_id="third", turn_id="withdraw", content=command
            ),
        )
        agent = ChatTaskAgent(
            agent_id=user,
            chat_store=chat,
            unified_memory=memory,
            user_projection_repositories=build_user_projection_repositories(shared_db),
        )
        admission = await agent.admit_context(context)
        assert admission.execution_mode == ExecutionMode.FORGET
        capabilities = await agent.resolve_capabilities(context, admission)
        request = await agent.build_execution_request(context, admission, capabilities)
        with language_context("zh-CN"):
            receipt = await agent.execute_request(context, request)
            if manual:
                from magi.memory.recall_citations import visible_citations

                assert receipt.response_text == t("chat.forget.ambiguous")
                links = receipt.message_payload["recalled_memories"]
                assert [item["record_ref"]["id"] for item in links] == [mixed, correction, original]
                assert all(item["evidence_event_ids"] == [item["record_ref"]["id"]] for item in links)
                assert all(token not in json.dumps(links) for token in ("B27", "D16", "X82", "E44"))
                assert await visible_citations(memory, links, user_id="another", is_local=True) == []
                assert await visible_citations(memory, links, user_id=user, is_local=True) == links
                assert await memory.forget_source_events([mixed], reason="user_request") == 1
                assert await visible_citations(memory, links, user_id=user, is_local=True) == links[1:]
                return
            assert receipt.response_text == t("chat.forget.withdrawn", count=2)
        await memory.shutdown()
        memory = await open_memory()

        for event_id in (original, correction):
            assert not await memory.l1.get_user_visible_event(event_id)
        assert (await memory.l1.get_user_visible_event(other))["content"] == "我的储物柜是 F42。"
        recall = await HybridRetrievalService(memory).query(
            RetrievalQuery(
                query="我的车停几号位？",
                user_id=user,
                session_id="fresh",
                query_mode="current_state",
            )
        )
        returned = json.dumps(asdict(recall), ensure_ascii=False)
        assert "B27" not in returned and "D16" not in returned
    finally:
        await memory.shutdown()
