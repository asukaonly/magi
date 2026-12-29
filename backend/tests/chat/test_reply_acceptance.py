"""Every reply surface belongs to exactly one admitted user turn."""
from __future__ import annotations

from _shared.stored_chat_turns import overwrite_stored_turn
from dataclasses import replace
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.chat_delivery import reply_port

from magi.agent.runtime.contracts import FactRecord
from magi.agent.task_agents.common import (
    AgentRunExecutionResult, ExecutionMode, ExecutionResult, IncomingFactKind, UserMessagePayload,
)
from magi.agent.task_agents.handlers.contracts import ChatRuntimeContext
from magi.agent.task_agents.handlers.run_contracts import AgentRun
from magi.agent.run_triggers import build_user_message_trigger
from magi.chat.contracts import ChatMessageRecord
from magi_chat_storage.outbound_delivery import insert_outbound_deliveries
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.chat.task_agent.postprocess_service import ChatPostProcessService
from magi.core.sqlite import sqlite_connection_async
from magi.delivery.routing import DeliveryPlan
from magi.delivery.contracts import DeliveryFanoutResult
from magi.events.events import EventTypes
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim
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
        assert await store.claim_admitted_run(claim=FIRST_CLAIM, updated_at_ms=1710000000002)
        fact = _fact("first")
        context = ChatRuntimeContext(
            latest_fact=fact, batch_facts=[fact], recent_facts=[fact],
            active_run=AgentRun(
                "s", "one", revision=1, root_turn_id="first", root_attempt=FIRST_COMMAND.attempt,
                trigger=build_user_message_trigger(source="api", requester="owner", content="hello", turn_id="first"),
            ),
            agent_id="owner", agent_type="chat", runtime_key="chat:owner",
            user_id="owner", session_id="s", history_key="owner::s", history=[], conversation_history=[],
            incoming_fact_kind=IncomingFactKind.USER_MESSAGE, latest_user_message="hello",
            latest_payload=UserMessagePayload(user_id="owner", session_id="s", content="hello", turn_id="first"),
        )
        emitter = AsyncMock()
        send = AsyncMock(return_value=DeliveryFanoutResult())
        service = ChatPostProcessService(
            agent_id="chat:owner", context_assembler=SimpleNamespace(tool_state_view=None),
            chat_store=store, get_event_emitter=lambda: emitter, delivery=reply_port(send),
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
async def test_delivery_uses_the_selected_command_after_a_late_observation(replies):
    store, service, context, emitter, send = replies
    context.batch_facts.append(FactRecord(agent_id="chat:local_user", event_type="ToolResult", payload={}))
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
@pytest.mark.parametrize(("attempt", "command"), [(0, None), (None, 101), (1, 101), (0, 102), (False, 101), (0, 101.0)])
async def test_invalid_admission_identity_cannot_fall_back_to_an_unmanaged_turn(replies, attempt, command):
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
    for name in ("list_messages", "reconcile_user_turn_terminal_surface"):
        spy = AsyncMock(wraps=getattr(store, name))
        monkeypatch.setattr(store, name, spy)
        calls.append(spy)
    await service.handle(context, ExecutionResult(mode=None, response_text=text, turn_id="first"))
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "terminal"
    for call in calls:
        call.assert_not_awaited()


@pytest.mark.asyncio
async def test_reaction_and_delivery_are_one_commit(replies, runtime_paths_with_schema, monkeypatch):
    store, service, context, emitter, send = replies
    present = AsyncMock()
    monkeypatch.setattr(service._runtime_notifier, "emit_turn_ux_plan", present)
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
    assert (await store.get_turn("first")).status == "running"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    assert await store.get_history_version("s") == version
    assert all(row.label is None for row in await store.list_messages(session_id="s"))
    emitter.emit_chat_response_event.assert_not_awaited()
    send.assert_not_awaited()
    present.assert_not_awaited()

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
    send.assert_not_awaited()
    present.assert_awaited_once()
    assert present.await_args.kwargs["turn_id"] == "first"
    assert present.await_args.kwargs["ux_plan"]["reaction_emoji"] == "👌"


@pytest.mark.asyncio
async def test_reaction_cannot_silently_skip_the_original_message(replies, runtime_paths_with_schema):
    store, service, context, _, send = replies
    with sqlite3.connect(runtime_paths_with_schema.chat_db_path) as db:
        db.execute("UPDATE chat_messages SET is_visible = 0 WHERE turn_id = 'first' AND role = 'user'")
    with pytest.raises(ValueError, match="visible user input"):
        await service.handle(context, ExecutionResult(mode=None, response_text="[[REACT:👌]]", turn_id="first"))
    assert (await store.get_turn("first")).status == "running"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    send.assert_not_awaited()


def _answer(message_id: str, kind: str = "assistant_final") -> ChatMessageRecord:
    return ChatMessageRecord(
        message_id, "s", "first", "owner", "assistant", kind, "answer",
        '{"rhythm":{"segment_index":0,"segment_count":1}}' if kind == "assistant_rhythm_segment" else "{}",
        True, True, 1710000000003, 2, None, None,
    )


FIRST_COMMAND = ChatInputOwner("s", "owner", ChatInputAttempt("first", 0, 101))
FIRST_CLAIM = ChatRunClaim(FIRST_COMMAND, "one", 1)


def _receipt(*, kind: str = "assistant_final") -> dict:
    return dict(
        messages=[_answer("replacement", kind)], post_turn_source="conversation",
        attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
        ux_plan={}, response_mode="final_only", started_at_ms=1710000000001, completed_at_ms=1710000000003,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["ready", "queued", "admitted"])
async def test_opening_cannot_take_over_a_user_delivery(replies, runtime_paths_with_schema, state):
    store, *_ = replies
    with sqlite3.connect(runtime_paths_with_schema.chat_db_path) as db:
        db.execute(
            "UPDATE chat_user_turn_delivery SET delivery_state=?, current_command_id=? WHERE turn_id='first'",
            (state, None if state == "ready" else 101),
        )
    assert await store.commit_bootstrap_opening(
        session_id="s", user_id="owner", turn_id="first", message_id="replacement",
        content="Hello", created_at_ms=1710000000003,
    ) is None
    assert (await store.get_turn("first")).status == "running"
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == state
    assert await store.list_ready_post_turn_outcomes() == []
    assert all(m.role == "user" for m in await store.list_messages(session_id="s"))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["assistant_final", "assistant_rhythm_segment"])
async def test_acceptance_never_replaces_or_appends_to_a_visible_segment(replies, kind):
    store, *_ = replies
    await store.append_message(_answer("original", "assistant_rhythm_segment"))
    assert await store.commit_user_turn_assistant_outcome(
        claim=FIRST_CLAIM, **_receipt(kind=kind),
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
        await store.commit_user_turn_assistant_outcome(claim=FIRST_CLAIM, **_receipt())
    assert (await store.get_message("partial")).is_visible
    assert await store.get_message("replacement") is None
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    with pytest.raises(RuntimeError, match="incomplete"):
        await store.finalize_user_turn_delivery_failure(
            owner=FIRST_COMMAND,
            user_message="failed", failure_stage="commit", error_type="RuntimeError", updated_at_ms=1710000000004,
        )
    assert (await store.get_message("partial")).is_visible
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    with sqlite3.connect(db_path) as db:
        db.execute("DROP TRIGGER ignore_retirement")
    assert await store.commit_user_turn_assistant_outcome(claim=FIRST_CLAIM, **_receipt())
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
        await store.commit_user_turn_assistant_outcome(claim=FIRST_CLAIM, **_receipt())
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
    assert not hasattr(content, "trace_summary")
    assert "trace_summary" not in content.to_dict()
    assert "trace_summary" not in service._get_event_emitter().emit_chat_response_event.await_args.kwargs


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


@pytest.fixture
async def traced_reply(replies, runtime_paths_with_schema):
    from magi.runtime_trace.store import RuntimeTraceStore
    from magi.runtime_trace.subscribers.runtime_trace_subscriber import RuntimeTraceSubscriber

    store, _, context, emitter, send = replies
    traces = RuntimeTraceStore(db_path=str(runtime_paths_with_schema.runtime_trace_db_path))
    await traces.initialize()
    bus = SimpleNamespace(publish=AsyncMock())
    subscriber = RuntimeTraceSubscriber(event_bus=bus, trace_store=traces)
    bus.publish.side_effect = subscriber._on_span_completed
    service = ChatPostProcessService(
        agent_id="chat:owner", context_assembler=SimpleNamespace(tool_state_view=None),
        chat_store=store, get_event_emitter=lambda: emitter, delivery=reply_port(send),
        runtime_trace_store=traces, event_bus=bus,
        chat_read_service_factory=lambda: SimpleNamespace(aget_display_message=AsyncMock(return_value=None)),
    )
    try:
        yield store, service, context, traces, subscriber, bus
    finally:
        await subscriber.drain()
        await traces.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["reply", "[[SILENT]]", "[[REACT:👌]]", None])
async def test_every_accepted_turn_closes_an_open_trace_exactly_once(traced_reply, text):
    from magi.agent.task_agents.common import CapabilitySelection
    from magi.agent.task_agents.handlers.contracts import TurnAdmissionDecision
    from magi.runtime_trace.chat_trace.read_service import ChatTraceReadService

    store, service, context, traces, subscriber, bus = traced_reply
    await service.record_capability_resolution(
        context, TurnAdmissionDecision(run_kind="chat", execution_mode=None), CapabilitySelection(),
    )
    await subscriber.drain()
    started = await traces.get_turn("first")
    assert started.status == "running"
    if text is None:
        assert await service.handle_pipeline_failure(
            source_fact=context.latest_fact, error=RuntimeError("sensitive provider request"), stage="execute",
        )
    else:
        await service.handle(context, ExecutionResult(mode=None, response_text=text, turn_id="first"))
    await subscriber.drain()
    accepted = await store.get_turn("first")
    detail = await traces.get_turn("first")
    from magi.core.client_events import ProductTurnControl
    hint, = [
        ProductTurnControl.model_validate_json(row.payload_json)
        for row in await traces.list_notifications(after_id=0) if row.channel == "execution_control"
    ]
    assert (hint.user_id, hint.session_id, hint.turn_id, hint.run_id) == ("owner", "s", "first", "one")
    assert hint.state == accepted.status and hint.can_cancel is False
    assert await traces.get_span("first:turn") is None
    from pathlib import Path
    reader = ChatTraceReadService(db_path=Path(traces.db_path))
    snapshot = await reader.aget_trace_snapshot(user_id="owner", session_id="s", turn_id="first")
    assert snapshot is not None
    root = snapshot.root
    assert root.id == "first:turn"
    assert [child.kind for child in root.children].count("response") == int(text == "reply")
    emitted = await traces.get_span("first:response_emit")
    assert detail.status == root.status == accepted.status == ("failed" if text is None else "completed")
    assert detail.ended_at_ms == accepted.completed_at_ms
    assert root.ended_at == accepted.completed_at_ms / 1000
    assert (emitted is not None) is (text == "reply")
    assert detail.response_preview == ("reply" if text == "reply" else None)
    assert "sensitive provider request" not in str(detail)
    assert "[[" not in str(detail)
    changes = [c.args[0].data for c in bus.publish.await_args_list]
    assert [span.status for span in changes if span.node_type == "turn"] == [
        "running", accepted.status,
    ]
    assert started.ended_at_ms is None and started.duration_ms is None


@pytest.mark.asyncio
async def test_delayed_start_and_foreign_turn_cannot_reopen_a_closed_trace(traced_reply):
    from magi.agent.task_agents.common import CapabilitySelection
    from magi.agent.task_agents.handlers.contracts import TurnAdmissionDecision
    from magi.runtime_trace.writer import RuntimeTraceWriter

    _, service, context, traces, subscriber, bus = traced_reply
    await service.record_capability_resolution(
        context, TurnAdmissionDecision(run_kind="chat", execution_mode=None), CapabilitySelection(),
    )
    await service.handle(context, ExecutionResult(mode=None, response_text="recorded", turn_id="first"))
    await subscriber.drain()
    closed = await traces.get_turn("first")
    assert closed.status == "completed"
    opening = next(c.args[0] for c in bus.publish.await_args_list if c.args[0].data.status == "running")
    await subscriber._on_span_completed(opening)
    await subscriber.drain()
    assert await traces.get_turn("first") == closed
    writer = RuntimeTraceWriter(traces)
    for other in ({"session_id": "foreign"}, {"user_id": "foreign"}, {"turn_id": "other"}):
        await writer.record_turn(replace(closed, **other, response_preview="not mine"))
    assert await traces.get_turn("first") == closed
    with pytest.raises(ValueError, match="turn trace"):
        await writer.project_span_completed(replace(opening.data, trace_id="different-trace"))
    assert await traces.get_turn("first") == closed


@pytest.mark.asyncio
async def test_direct_domain_receipt_records_one_closed_trace_without_synthetic_start(traced_reply):
    _, service, context, traces, subscriber, bus = traced_reply
    await service.handle(context, ExecutionResult(mode=ExecutionMode.REMEMBER, response_text="recorded", turn_id="first"))
    await subscriber.drain()
    observed = [c.args[0].data for c in bus.publish.await_args_list]
    assert [row.status for row in observed if row.node_type == "turn"] == ["completed"]
    assert (await traces.get_turn("first")).mode == ExecutionMode.REMEMBER.value


@pytest.mark.asyncio
async def test_admitted_reply_rejects_cross_turn_attempt_even_with_same_command(replies):
    from magi.chat.task_agent.postprocess.outcome_writer import AdmittedReply

    store, _, context, _, _ = replies
    with pytest.raises(ValueError, match="admitted user turn"):
        AdmittedReply(await store.get_turn("second"), context.active_run.claim)


@pytest.mark.asyncio
async def test_an_unbound_reply_cannot_finish_a_live_owner(replies):
    store, *_ = replies
    with pytest.raises(TypeError):
        await store.commit_user_turn_assistant_outcome(owner=FIRST_COMMAND, **_receipt())
    for stale in (replace(FIRST_CLAIM, revision=0), replace(FIRST_CLAIM, run_id="another")):
        assert await store.commit_user_turn_assistant_outcome(claim=stale, **_receipt()) is None
    assert (await store.get_turn("first")).status == "running"
    assert await store.get_message("replacement") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["prepare", "commit"])
@pytest.mark.parametrize("change", ["revision", "run", "not_root"])
async def test_changed_run_cannot_publish_a_prepared_reply(replies, monkeypatch, when, change):
    store, service, context, emitter, send = replies
    first = await store.get_turn("first")
    changed = {
        "revision": replace(first, run_revision=2),
        "run": replace(first, run_id="another"),
        "not_root": replace(first, run_disposition="message"),
    }[change]
    write = store.commit_user_turn_assistant_outcome

    async def rotate(**kwargs):
        assert kwargs["claim"] == FIRST_CLAIM
        await overwrite_stored_turn(store, changed)
        return await write(**kwargs)

    commit = AsyncMock(side_effect=rotate)
    monkeypatch.setattr(store, "commit_user_turn_assistant_outcome", commit)
    if when == "prepare":
        await overwrite_stored_turn(store, changed)

    outcome = await service.handle(context, ExecutionResult(mode=None, response_text="private draft", turn_id="first"))
    assert not outcome.emitted
    assert commit.await_count == int(when == "commit")
    assert await store.get_turn("first") == changed
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    assert all(message.role == "user" for message in await store.list_messages(session_id="s"))
    assert await store.list_ready_post_turn_outcomes() == []
    emitter.emit_chat_response_event.assert_not_awaited()
    send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["partial", "uncertain", "failed", "blocked", "completed"])
@pytest.mark.parametrize("streamed", [False, True])
async def test_control_closes_with_the_accepted_outcome_for_every_delivery(traced_reply, state, streamed):
    from magi.core.client_events import ProductTurnControl

    store, service, context, traces, *_ = traced_reply
    result = AgentRunExecutionResult(
        mode=None, response_text="Recorded outcome", turn_id="first", streamed=streamed,
        execution_outcome=(
            {"status": "completed", "delivery_status": state}
            if state in {"partial", "uncertain", "completed"} else {"status": state}
        ),
    )
    await service.handle(context, result)
    hint, = [
        ProductTurnControl.model_validate_json(row.payload_json)
        for row in await traces.list_notifications(after_id=0) if row.channel == "execution_control"
    ]
    assert (hint.user_id, hint.session_id, hint.turn_id, hint.run_id) == ("owner", "s", "first", "one")
    assert hint.state == (await store.get_turn("first")).status == state
    assert hint.can_cancel is False


@pytest.mark.asyncio
async def test_completion_hint_error_cannot_change_an_accepted_reply(replies, monkeypatch):
    store, service, context, emitter, send = replies
    publish = AsyncMock(side_effect=OSError("offline"))
    monkeypatch.setattr(service._runtime_notifier, "emit_execution_control", publish)
    result = ExecutionResult(mode=None, response_text="Visible", turn_id="first")
    assert (await service.handle(context, result)).emitted
    assert (await store.get_turn("first")).status == "completed"
    publish.assert_awaited_once()
    emitter.emit_chat_response_event.assert_awaited_once()
    send.assert_awaited_once()


@pytest.mark.asyncio
async def test_accepted_status_is_announced_even_when_channel_delivery_raises(replies, monkeypatch):
    store, service, context, _, send = replies
    publish = AsyncMock()
    monkeypatch.setattr(service._runtime_notifier, "emit_execution_control", publish)
    send.side_effect = OSError("offline")
    with pytest.raises(OSError, match="offline"):
        await service.handle(context, ExecutionResult(mode=None, response_text="Visible", turn_id="first"))
    assert (await store.get_turn("first")).status == "completed"
    publish.assert_awaited_once()
    assert publish.await_args.kwargs["state"] == "completed"


@pytest.mark.asyncio
async def test_conversation_cannot_claim_opening_exemption(replies):
    store, *_ = replies
    outcome = _receipt()
    outcome["post_turn_source"] = "bootstrap"
    with pytest.raises(ValueError, match="interaction source"):
        await store.commit_user_turn_assistant_outcome(claim=FIRST_CLAIM, **outcome)
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    assert (await store.get_turn("first")).status == "running"
    assert await store.get_message("replacement") is None
