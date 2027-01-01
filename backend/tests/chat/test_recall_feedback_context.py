from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from _shared.chat_inputs import accept_chat_input
from _shared.memory_events import correct_original
from magi.agent.task_agents.handlers.recall_feedback import build_recall_feedback_prompt

import pytest

from magi.chat import ChatMessageRecord
from magi.chat.storage.sqlite_store import SqliteChatRepository as ChatStore
from magi.chat.task_agent.recall_feedback_context import ChatRecallFeedbackContextMixin
from magi.events.recall_feedback import RecallFeedbackKind, RecallFeedbackRequest


class _Resolver(ChatRecallFeedbackContextMixin):
    def __init__(self, chat_store: ChatStore, db_path: Path) -> None:
        self._chat_store = chat_store
        self._llm_pool = None
        self.llm = None
        self.rows = [
            {"event_id": key, "user_id": "user-1", "l1_retrieval_scope": "fact_authoritative",
             "source": "browser", "event_type": "visit", "timestamp": 1}
            for key in ("event-1", "event-2")
        ]
        self.unified_memory = SimpleNamespace(
            l1=SimpleNamespace(fetch_events=AsyncMock(return_value=self.rows), mutation_version=1),
            memory_db_path=str(db_path), memory_operation_epoch=lambda: 0,
            memory_clear_in_progress=lambda: False, l3=None,
        )


async def _seed_memory_answer(store: ChatStore) -> None:
    await accept_chat_input(store,
        session_id="session-1",
        user_id="user-1",
        turn_id="turn-1",
        message_text="What did I browse?",
        created_at_ms=100,
    )
    await store.append_message(
        ChatMessageRecord(
            message_id="assistant-1",
            session_id="session-1",
            turn_id="turn-1",
            user_id="user-1",
            role="assistant",
            message_kind="assistant_final",
            content_text="You browsed two pages.",
            payload_json=json.dumps(
                {
                    "recalled_memories": [
                        {
                            "kind": "event",
                            "source_layer": "L1",
                            "statement": "Visited example.com",
                            "topic": "example.com",
                            "feedback_ref": "event:event-1",
                        },
                        {
                            "kind": "event",
                            "source_layer": "L1",
                            "statement": "Visited docs.example.com",
                            "topic": "docs.example.com",
                            "feedback_ref": "event:event-2",
                        },
                    ],
                    "recalled_memory_summary": {
                        "coverage_kind": "exhaustive",
                        "can_claim_total": True,
                        "total_count": 2,
                    },
                }
            ),
            is_final=True,
            is_visible=True,
            created_at_ms=150,
            sequence_no=2,
            replaces_message_id=None,
            replaced_by_message_id=None,
        )
    )


@pytest.mark.asyncio
async def test_item_feedback_removes_only_the_targeted_snapshot_record(
    runtime_paths_with_schema,
) -> None:
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await store.initialize()
    await _seed_memory_answer(store)

    context = await _Resolver(store, runtime_paths_with_schema.memory_db_path)._resolve_recall_feedback_context(
        SimpleNamespace(
            user_id="user-1",
            session_id="session-1",
            recall_feedback=RecallFeedbackRequest(
                kind=RecallFeedbackKind.ITEM_IRRELEVANT,
                target_message_id="assistant-1",
                finding_ref="event:event-1",
            ),
        )
    )

    assert context is not None
    assert context.valid is True
    assert context.original_question == "What did I browse?"
    assert [item["feedback_ref"] for item in context.recalled_memories] == ["event:event-2"]
    assert context.recalled_memory_summary is None


@pytest.mark.asyncio
async def test_answer_feedback_keeps_the_exact_displayed_evidence_snapshot(
    runtime_paths_with_schema,
) -> None:
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await store.initialize()
    await _seed_memory_answer(store)

    context = await _Resolver(store, runtime_paths_with_schema.memory_db_path)._resolve_recall_feedback_context(
        SimpleNamespace(
            user_id="user-1",
            session_id="session-1",
            recall_feedback=RecallFeedbackRequest(
                kind=RecallFeedbackKind.ANSWER_EVIDENCE_MISMATCH,
                target_message_id="assistant-1",
            ),
        )
    )

    assert context is not None
    assert context.valid is True
    assert len(context.recalled_memories) == 2
    assert context.recalled_memory_summary == {
        "coverage_kind": "exhaustive",
        "can_claim_total": True,
        "total_count": 2,
    }
    prompt = build_recall_feedback_prompt(context)
    assert "total_count" not in prompt
    assert "can_claim_total" not in prompt


@pytest.mark.asyncio
async def test_feedback_on_a_correction_keeps_the_original_question(
    runtime_paths_with_schema,
) -> None:
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await store.initialize()
    await _seed_memory_answer(store)
    await accept_chat_input(store,
        session_id="session-1",
        user_id="user-1",
        turn_id="turn-2",
        message_text="That first record was irrelevant.",
        created_at_ms=200,
    )
    await store.append_message(
        ChatMessageRecord(
            message_id="assistant-2",
            session_id="session-1",
            turn_id="turn-2",
            user_id="user-1",
            role="assistant",
            message_kind="assistant_final",
            content_text="Then only the docs page is supported.",
            payload_json=json.dumps(
                {
                    "corrects_message_id": "assistant-1",
                    "recalled_memories": [
                        {
                            "kind": "event",
                            "source_layer": "L1",
                            "statement": "Visited docs.example.com",
                            "topic": "docs.example.com",
                            "feedback_ref": "event:event-2",
                        }
                    ],
                }
            ),
            is_final=True,
            is_visible=True,
            created_at_ms=250,
            sequence_no=2,
            replaces_message_id=None,
            replaced_by_message_id=None,
        )
    )

    context = await _Resolver(store, runtime_paths_with_schema.memory_db_path)._resolve_recall_feedback_context(
        SimpleNamespace(
            user_id="user-1",
            session_id="session-1",
            recall_feedback=RecallFeedbackRequest(
                kind=RecallFeedbackKind.ANSWER_EVIDENCE_MISMATCH,
                target_message_id="assistant-2",
            ),
        )
    )

    assert context is not None
    assert context.valid is True
    assert context.original_question == "What did I browse?"
    assert [item["feedback_ref"] for item in context.recalled_memories] == ["event:event-2"]


@pytest.mark.asyncio
async def test_feedback_cannot_target_another_session(
    runtime_paths_with_schema,
) -> None:
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await store.initialize()
    await _seed_memory_answer(store)

    context = await _Resolver(store, runtime_paths_with_schema.memory_db_path)._resolve_recall_feedback_context(
        SimpleNamespace(
            user_id="user-1",
            session_id="session-2",
            recall_feedback=RecallFeedbackRequest(
                kind=RecallFeedbackKind.ANSWER_EVIDENCE_MISMATCH,
                target_message_id="assistant-1",
            ),
        )
    )

    assert context is not None
    assert context.valid is False
    assert context.error_code == "target_message_unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["removed", "other_user", "private", "corrected"])
async def test_feedback_strips_unavailable_sources_summary_and_answer(
    runtime_paths_with_schema, condition: str,
) -> None:
    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await store.initialize()
    await _seed_memory_answer(store)
    resolver = _Resolver(store, runtime_paths_with_schema.memory_db_path)
    if condition == "removed":
        resolver.rows.pop(0)
    elif condition == "other_user":
        resolver.rows[0]["user_id"] = "other"
    elif condition == "private":
        resolver.rows[0]["metadata_json"] = {"exclude_from_llm": True}
    else:
        await correct_original(runtime_paths_with_schema.memory_db_path, "event-1")
    request = SimpleNamespace(
        user_id="user-1", session_id="session-1",
        recall_feedback=RecallFeedbackRequest(
            kind=RecallFeedbackKind.ANSWER_EVIDENCE_MISMATCH, target_message_id="assistant-1",
        ),
    )
    context = await resolver._resolve_recall_feedback_context(request)
    assert context and context.valid
    assert [item["feedback_ref"] for item in context.recalled_memories] == ["event:event-2"]
    assert not context.previous_answer_excerpt and not context.recalled_memory_summary
    prompt = build_recall_feedback_prompt(context)
    assert "Visited example.com" not in prompt and "two pages" not in prompt
    assert "docs.example.com" in prompt
    if condition == "private":
        resolver._llm_pool = SimpleNamespace(
            resolve=lambda _: SimpleNamespace(adapter=SimpleNamespace(base_url="http://localhost:8000")),
        )
        local = await resolver._resolve_recall_feedback_context(request)
        assert local and len(local.recalled_memories) == 2
    resolver.rows.clear()
    unavailable = await resolver._resolve_recall_feedback_context(request)
    assert unavailable and not unavailable.valid and not unavailable.previous_answer_excerpt


@pytest.mark.asyncio
async def test_history_only_displays_current_citations(runtime_paths_with_schema, monkeypatch) -> None:
    from magi.api.routers import messages_content

    store = ChatStore(db_path=str(runtime_paths_with_schema.chat_db_path))
    await store.initialize()
    await _seed_memory_answer(store)
    resolver = _Resolver(store, runtime_paths_with_schema.memory_db_path)
    resolver.rows.pop(0)
    target = await store.get_message("assistant-1")
    page = {
        "revision": "test:1",
        "messages": [{"payload": json.loads(target.payload_json), "content": target.content_text}],
    }
    monkeypatch.setattr(messages_content, "get_unified_memory", lambda: resolver.unified_memory)
    monkeypatch.setattr(messages_content, "require_chat_read_service",
                        lambda: SimpleNamespace(aget_history_page=AsyncMock(return_value=page)))
    history = await messages_content.get_conversation_history(user_id="user-1", session_id="session-1")
    payload = history["messages"][0]["payload"]
    assert [item["feedback_ref"] for item in payload["recalled_memories"]] == ["event:event-2"]
    assert "recalled_memory_summary" not in payload
    assert history["messages"][0]["content"] == target.content_text


@pytest.mark.asyncio
async def test_derived_citations_require_the_same_revision_and_every_visible_original(runtime_paths_with_schema) -> None:
    from magi.memory.recall_citations import visible_citations

    rows = [{"event_id": "safe", "user_id": "user", "l1_retrieval_scope": "fact_authoritative",
             "source": "manual", "event_type": "note", "timestamp": 1}]
    relationship = {"triple_id": "edge", "updated_at": 3, "evidence_event_ids": ["safe"]}
    memory = SimpleNamespace(
        l1=SimpleNamespace(fetch_events=AsyncMock(return_value=rows)),
        memory_db_path=str(runtime_paths_with_schema.memory_db_path),
        l2=SimpleNamespace(
            list_current_relationships=AsyncMock(return_value=[relationship]),
        ),
    )
    item = {"feedback_ref": "relationship:edge", "record_revision": 3, "statement": "Derived"}

    async def read() -> list[dict]:
        return await visible_citations(memory, [item], user_id="user", is_local=False)

    assert await read() == [item]
    relationship["evidence_event_ids"].append("missing")
    assert await read() == []
    relationship["evidence_event_ids"].pop()
    relationship["updated_at"] = 4
    assert await read() == []



@pytest.mark.asyncio
async def test_source_withdrawal_preserves_unrelated_citations_and_transfer_digest(tmp_path, runtime_paths_with_schema):
    from _shared.db_schema import apply_chain_schema
    from _shared.storage_plugins import start, stop
    from magi_chat_storage.snapshots import RelationalChatStateTransfer
    from magi.config.storage_models import StructuredStorageSettings
    from magi.db.logical_transfer import snapshot_digest
    from magi.utils.runtime import RuntimePaths

    paths = RuntimePaths(base_dir=tmp_path / "original")
    runtime, module = await start(paths, StructuredStorageSettings())
    try:
        store = runtime.chat.store
        await _seed_memory_answer(store)
        assert await store.forget_recall_citations(event_ids=["event-1"]) == 1
        assert await store.forget_recall_citations(event_ids=["event-1"]) == 0
        snapshot = await runtime.chat.state_transfer.export_state()
        assert "Visited example.com" not in snapshot.model_dump_json()
        assert "Visited docs.example.com" in snapshot.model_dump_json()
        destination = tmp_path / "transfer.db"
        apply_chain_schema("chat", destination)
        restored = ChatStore(db_path=str(destination))
        transfer = RelationalChatStateTransfer(restored.database)
        await transfer.import_state(snapshot)
        assert snapshot_digest(await transfer.export_state()) == snapshot_digest(snapshot)
        assert (await restored.get_message("assistant-1")).content_text == "You browsed two pages."
        context = await _Resolver(restored, runtime_paths_with_schema.memory_db_path)._resolve_recall_feedback_context(
            SimpleNamespace(
                user_id="user-1", session_id="session-1",
                recall_feedback=RecallFeedbackRequest(
                    kind=RecallFeedbackKind.ANSWER_EVIDENCE_MISMATCH,
                    target_message_id="assistant-1",
                ),
            )
        )
        assert context.valid and context.previous_answer_excerpt == ""
        assert context.recalled_memory_summary is None
        assert [item["feedback_ref"] for item in context.recalled_memories] == ["event:event-2"]
    finally:
        await stop(runtime, module)
