"""Every reply surface belongs to exactly one admitted user turn."""
from __future__ import annotations

from dataclasses import replace
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.agent.runtime.contracts import FactRecord
from magi.agent.task_agents.common import (
    AgentRunExecutionResult, ExecutionMode, ExecutionResult, IncomingFactKind, UserMessagePayload,
)
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.chat.contracts import ChatMessageRecord
from magi.chat.storage.outbound_delivery import insert_outbound_deliveries
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.postprocess_service import ChatPostProcessService
from magi.core.sqlite import sqlite_connection_async
from magi.delivery.routing import DeliveryPlan
from magi.delivery.contracts import DeliveryFanoutResult
from magi.events.events import EventTypes
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.endpoints import EndpointRef
from magi_plugin_sdk.persistence_errors import PersistenceConflictError


def _fact(turn_id: str) -> FactRecord:
    return FactRecord(
        agent_id="chat:owner", agent_type="chat", agent_instance_id="owner", event_type=EventTypes.USER_MESSAGE,
        timestamp=1710000000.0, correlation_id=f"corr-{turn_id}",
        delivery_attempt_no=0, runtime_command_id=101,
        payload={"content": "hello", "user_id": "owner", "session_id": "s", "turn_id": turn_id},
    )


@pytest.fixture
async def replies(runtime_paths_with_schema):
    store = SqliteChatRepository(db_path=str(runtime_paths_with_schema.chat_db_path), runtime_paths=runtime_paths_with_schema)
    await store.initialize()
    try:
        for turn_id in ("first", "second"):
            await store.create_user_turn_once(
                session_id="s", user_id="owner", turn_id=turn_id, message_text="hello", created_at_ms=1710000000000,
                runtime_envelope={
                    "source": "api", "user_id": "owner", "session_id": "s", "turn_id": turn_id, "message": "hello",
                    "attachments": [], "workspace_path": None, "interaction_kind": None, "metadata": {},
                    "runtime_namespace": "desktop",
                },
                request_fingerprint=f"fp-{turn_id}",
            )
            for transition in (store.mark_user_turn_delivery_queued, store.mark_user_turn_delivery_admitted):
                assert await transition(
                    turn_id=turn_id, delivery_attempt_no=0, command_id=101, updated_at_ms=1710000000001,
                )
        fact = _fact("first")
        context = ChatRuntimeContext(
            latest_fact=fact, batch_facts=[fact], recent_facts=[fact],
            agent_id="owner", agent_type="chat", runtime_key="chat:owner",
            user_id="owner", session_id="s", history_key="owner::s", history=[], conversation_history=[],
            incoming_fact_kind=IncomingFactKind.USER_MESSAGE, latest_user_message="hello",
            latest_payload=UserMessagePayload(user_id="owner", session_id="s", content="hello", turn_id="first"),
        )
        emitter = AsyncMock()
        send = AsyncMock(return_value=DeliveryFanoutResult())
        service = ChatPostProcessService(
            agent_id="chat:owner", context_assembler=SimpleNamespace(tool_state_view=None),
            chat_store=store, get_event_emitter=lambda: emitter, deliver_final_response=send,
        )
        yield store, service, context, emitter, send
    finally:
        await store.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["private", "[[SILENT]]", "[[REACT:👌]]", "[[STICKER:st_" + "1" * 24 + "]]"])
async def test_result_cannot_redirect_reply_or_create_an_asset(replies, text, monkeypatch):
    store, service, context, emitter, send = replies
    mutation = AsyncMock(return_value=({}, {}))
    monkeypatch.setattr("magi.chat.task_agent.postprocess_service.run_chat_asset_mutation", mutation)
    result = ExecutionResult(mode=None, response_text=text, turn_id="second")
    with pytest.raises(ValueError, match="admitted user turn"):
        await service.handle(context, result)
    send.assert_not_awaited()
    mutation.assert_not_awaited()
    emitter.emit_chat_response_event.assert_not_awaited()
    assert all(message.role == "user" for message in await store.list_messages(session_id="s"))
    assert (await store.get_turn("second")).status != "completed"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["missing", "session", "owner", "source", "stored"])
async def test_typed_owner_and_turn_must_match_source_and_store(replies, changed):
    store, service, context, emitter, send = replies
    if changed == "missing":
        context.latest_payload.turn_id = None
    elif changed == "session":
        context.latest_payload.session_id = "other"
    elif changed == "owner":
        context.latest_payload.user_id = "other"
    elif changed == "source":
        context.latest_fact = _fact("second")
    else:
        context.session_id = context.latest_payload.session_id = context.latest_fact.payload["session_id"] = "other"
    with pytest.raises(ValueError, match="admitted user turn"):
        await service.handle(context, ExecutionResult(mode=None, response_text="secret", turn_id="first"))
    send.assert_not_awaited()
    emitter.emit_chat_response_event.assert_not_awaited()
    assert (await store.get_turn("first")).status != "completed"


@pytest.mark.asyncio
async def test_only_the_planner_fact_supplies_delivery_identity_in_a_mixed_batch(replies):
    store, service, context, emitter, send = replies
    context.planner_fact = context.latest_fact
    context.planner_fact_kind = IncomingFactKind.USER_MESSAGE
    context.latest_fact = _fact("second")
    context.batch_facts.append(context.latest_fact)
    await service.handle(context, ExecutionResult(mode=None, response_text="yes", turn_id="first"))
    assert (await store.get_turn("first")).status == "completed"
    assert (await store.get_turn("second")).status != "completed"
    assert send.await_args.kwargs["content"].turn_id == "first"
    assert emitter.emit_chat_response_event.await_args.kwargs["correlation_id"] == "corr-first"


@pytest.mark.asyncio
async def test_fact_only_cannot_create_an_assistant_reply(replies):
    store, service, context, emitter, send = replies
    await service.handle(context, ExecutionResult(mode=ExecutionMode.FACT_ONLY, response_text="ignored", turn_id="first"))
    assert (await store.get_turn("first")).status != "completed"
    emitter.emit_chat_response_event.assert_not_awaited()
    send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["none", "reaction_only"])
async def test_receipt_cannot_be_hidden_by_a_presentation_hint(replies, mode):
    store, service, context, emitter, send = replies
    result = AgentRunExecutionResult(
        mode=None, response_text="Part one", turn_id="first", ux_plan={"assistant_surface_mode": mode},
        execution_outcome={"status": "completed", "delivery_status": "partial"},
    )
    await service.handle(context, result)
    turn = await store.get_turn("first")
    assert turn.status == "partial" and turn.response_mode == "final_only"
    messages = [m for m in await store.list_messages(session_id="s") if m.role == "assistant"]
    assert len(messages) == 1 and "Part one" in messages[0].content_text
    assert send.await_args.kwargs["content"].text == messages[0].content_text
    emitter.emit_chat_response_event.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(("attempt", "command"), [(0, None), (None, 101)])
async def test_half_an_admission_identity_cannot_fall_back_to_an_unmanaged_turn(replies, attempt, command):
    store, service, context, emitter, send = replies
    context.latest_fact.delivery_attempt_no = attempt
    context.latest_fact.runtime_command_id = command
    result = ExecutionResult(mode=None, response_text="late", turn_id="first")
    outcome = await service.handle(context, result)
    assert not outcome.emitted
    assert (await store.get_turn("first")).status != "completed"
    emitter.emit_chat_response_event.assert_not_awaited()
    send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["done", "[[SILENT]]", "[[REACT:👌]]"])
async def test_acceptance_closes_the_turn_without_session_scans_or_a_second_update(replies, text, monkeypatch):
    store, service, context, _, _ = replies
    calls = []
    for name in ("list_messages", "mark_user_turn_delivery_terminal", "reconcile_user_turn_terminal_surface"):
        spy = AsyncMock(wraps=getattr(store, name))
        monkeypatch.setattr(store, name, spy)
        calls.append(spy)
    await service.handle(context, ExecutionResult(mode=None, response_text=text, turn_id="first"))
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "terminal"
    for call in calls:
        call.assert_not_awaited()


@pytest.mark.asyncio
async def test_reaction_and_delivery_are_one_commit(replies, runtime_paths_with_schema):
    store, service, context, emitter, send = replies
    db_path = runtime_paths_with_schema.chat_db_path
    version = await store.get_history_version("s")
    with sqlite3.connect(db_path) as db:
        db.execute("""
            CREATE TRIGGER reject_reaction BEFORE UPDATE OF label_json ON chat_messages
            WHEN NEW.turn_id = 'first'
            BEGIN SELECT RAISE(ABORT, 'reaction not accepted'); END
        """)

    def reaction():
        return ExecutionResult(mode=None, response_text="[[REACT:👌]]", turn_id="first")

    with pytest.raises(PersistenceConflictError):
        await service.handle(context, reaction())
    assert (await store.get_turn("first")).status == "queued"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    assert await store.get_history_version("s") == version
    assert all(row.label is None for row in await store.list_messages(session_id="s"))
    emitter.emit_chat_response_event.assert_not_awaited()
    send.assert_not_awaited()

    with sqlite3.connect(db_path) as db:
        db.execute("DROP TRIGGER reject_reaction")
    await service.handle(context, reaction())
    await service.handle(context, reaction())
    assert (await store.get_turn("first")).status == "completed"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "terminal"
    assert await store.get_history_version("s") == version + 1
    messages = {row.turn_id: row for row in await store.list_messages(session_id="s")}
    assert messages["first"].label.to_dict() == {
        "kind": "emoji", "text": "👌", "applied_by": "assistant", "source": "reaction_only",
        "created_at_ms": messages["first"].created_at_ms,
    }
    assert messages["second"].label is None
    emitter.emit_chat_response_event.assert_not_awaited()
    send.assert_awaited_once()
    assert send.await_args.kwargs["content"].text == "👌"


@pytest.mark.asyncio
async def test_reaction_cannot_silently_skip_the_original_message(replies, runtime_paths_with_schema):
    store, service, context, _, send = replies
    with sqlite3.connect(runtime_paths_with_schema.chat_db_path) as db:
        db.execute("UPDATE chat_messages SET is_visible = 0 WHERE turn_id = 'first' AND role = 'user'")
    with pytest.raises(ValueError, match="visible user input"):
        await service.handle(context, ExecutionResult(mode=None, response_text="[[REACT:👌]]", turn_id="first"))
    assert (await store.get_turn("first")).status == "queued"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    send.assert_not_awaited()


def _answer(message_id: str, kind: str = "assistant_final") -> ChatMessageRecord:
    return ChatMessageRecord(
        message_id, "s", "first", "owner", "assistant", kind, "answer",
        '{"rhythm":{"segment_index":0,"segment_count":1}}' if kind == "assistant_rhythm_segment" else "{}",
        True, True, 1710000000003, 2, None, None,
    )


def _receipt(*, kind: str = "assistant_final") -> dict:
    return dict(
        turn_id="first", messages=[_answer("replacement", kind)], post_turn_source="conversation",
        attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
        ux_plan={}, response_mode="final_only", started_at_ms=1710000000001, completed_at_ms=1710000000003,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["ready", "queued", "admitted"])
async def test_unmanaged_writer_cannot_take_over_a_user_delivery(replies, runtime_paths_with_schema, state):
    store, *_ = replies
    with sqlite3.connect(runtime_paths_with_schema.chat_db_path) as db:
        db.execute(
            "UPDATE chat_user_turn_delivery SET delivery_state=?, current_command_id=? WHERE turn_id='first'",
            (state, None if state == "ready" else 101),
        )
    assert await store.commit_unmanaged_assistant_outcome(**_receipt()) is None
    assert (await store.get_turn("first")).status == "queued"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == state
    assert await store.list_ready_post_turn_outcomes() == []
    assert all(m.role == "user" for m in await store.list_messages(session_id="s"))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["assistant_final", "assistant_rhythm_segment"])
async def test_acceptance_never_replaces_or_appends_to_a_visible_segment(replies, kind):
    store, *_ = replies
    await store.append_message(_answer("original", "assistant_rhythm_segment"))
    assert await store.commit_user_turn_assistant_outcome(
        delivery_attempt_no=0, command_id=101, **_receipt(kind=kind),
    ) is None
    messages = await store.list_messages(session_id="s")
    assert [m.message_id for m in messages if m.role == "assistant" and m.is_visible] == ["original"]


@pytest.mark.asyncio
async def test_only_incomplete_unpublished_rows_can_be_retired_by_a_replacement(replies, runtime_paths_with_schema):
    store, *_ = replies
    await store.append_message(replace(
        _answer("partial", "assistant_rhythm_segment"),
        payload_json='{"rhythm":{"segment_index":0,"segment_count":2}}',
    ))
    db_path = runtime_paths_with_schema.chat_db_path
    with sqlite3.connect(db_path) as db:
        db.execute("""
            CREATE TRIGGER ignore_retirement BEFORE UPDATE OF is_visible ON chat_messages
            WHEN OLD.message_id = 'partial'
            BEGIN SELECT RAISE(IGNORE); END
        """)
    with pytest.raises(RuntimeError, match="incomplete"):
        await store.commit_user_turn_assistant_outcome(delivery_attempt_no=0, command_id=101, **_receipt())
    assert (await store.get_message("partial")).is_visible
    assert await store.get_message("replacement") is None
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    with pytest.raises(RuntimeError, match="incomplete"):
        await store.finalize_user_turn_delivery_failure(
            turn_id="first", delivery_attempt_no=0, command_id=101,
            user_message="failed", failure_stage="commit", error_type="RuntimeError", updated_at_ms=1710000000004,
        )
    assert (await store.get_message("partial")).is_visible
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    with sqlite3.connect(db_path) as db:
        db.execute("DROP TRIGGER ignore_retirement")
    assert await store.commit_user_turn_assistant_outcome(delivery_attempt_no=0, command_id=101, **_receipt())
    assert not (await store.get_message("partial")).is_visible
    assert (await store.get_message("replacement")).is_visible


@pytest.mark.asyncio
async def test_outbound_intent_prevents_rewriting_an_incomplete_reply(replies):
    store, *_ = replies
    await store.append_message(replace(
        _answer("partial", "assistant_rhythm_segment"),
        payload_json='{"rhythm":{"segment_index":0,"segment_count":2}}',
    ))
    async with sqlite_connection_async(store.db_path, profile="mixed") as db:
        await insert_outbound_deliveries(
            db, content=DeliveryContent("answer", message_id="partial"),
            plan=DeliveryPlan("s", "owner", (EndpointRef("phone", "message", "owner"),)),
            now_ms=1710000000003,
        )
        await db.commit()
    with pytest.raises(RuntimeError, match="incomplete"):
        await store.commit_user_turn_assistant_outcome(delivery_attempt_no=0, command_id=101, **_receipt())
    assert (await store.get_message("partial")).is_visible
    assert await store.get_message("replacement") is None
    delivery, = await store.list_outbound_deliveries(message_id="partial")
    assert delivery.state == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["valid", "stale", "missing", "unavailable"])
async def test_notification_reads_only_the_accepted_turn_summary(replies, mode):
    store, service, context, _, send = replies
    full_reads = []
    observed = []
    summary = {"turn_id": "first", "trace_available": True, "headline": "Done"}

    class Summaries:
        async def aget_trace_summary(self, *, user_id, session_id, turn_id):
            observed.append((user_id, session_id, turn_id, (await store.get_turn(turn_id)).status))
            if mode == "unavailable":
                raise OSError("Offline")
            if mode == "missing":
                return None
            return summary if mode == "valid" else {**summary, "turn_id": "second"}

        def get_trace_snapshot(self, **kwargs):
            full_reads.append(kwargs)
            return {"summary": summary, "context_sent": {"private": "not for notifications"}}

    service._trace_read_service = Summaries()
    await service.handle(context, ExecutionResult(mode=None, response_text="yes", turn_id="first"))
    assert full_reads == []
    assert observed == [("owner", "s", "first", "completed")]
    content = send.await_args.kwargs["content"]
    assert content.trace_available is (mode == "valid")
    assert content.trace_summary == (summary if mode == "valid" else None)


@pytest.mark.asyncio
async def test_admitted_reply_forwards_only_surface_inputs_to_the_rhythm_planner(replies, monkeypatch):
    from magi.agent import response_rhythm

    store, service, context, _, send = replies
    planner = response_rhythm.ResponseRhythmPlanner()
    monkeypatch.setattr(planner, "_is_enabled", lambda: True)
    monkeypatch.setattr(response_rhythm, "_compute_delay_ms", lambda *args, **kwargs: 0)
    observe = AsyncMock(wraps=planner.plan)
    monkeypatch.setattr(planner, "plan", observe)
    service._response_rhythm_planner = planner

    await service.handle(context, ExecutionResult(mode=None, response_text="alpha‖beta", turn_id="first"))

    observe.assert_awaited_once()
    observed = observe.await_args.kwargs
    assert set(observed) == {"response_text", "streamed", "ux_plan"}
    assert observed["response_text"] == "alpha‖beta"
    assert observed["streamed"] is False and observed["ux_plan"]["assistant_surface_mode"] == "final_only"
    messages = await store.list_messages_for_turn(turn_id="first")
    assert [row.content_text for row in messages if row.role == "assistant"] == ["alpha", "beta"]
    assert [call.kwargs["content"].text for call in send.await_args_list] == ["alpha", "beta"]
