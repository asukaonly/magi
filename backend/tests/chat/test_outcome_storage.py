"""The selected chat store owns the visible response and admission together."""

from _shared.stored_chat_turns import overwrite_stored_turn
import asyncio
from dataclasses import replace

import pytest

from magi_plugin_sdk.persistence_errors import PersistenceConflictError
from magi_plugin_sdk.storage_models.chat import ChatSessionRecord
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.endpoints import EndpointRef

from _shared.accepted_chat_outcome import commit_first_delivery
from _shared.db_schema import apply_chain_schema
from _shared.mysql_fixtures import create_turn, mysql_chat as mysql_chat
from magi.chat.contracts import ChatMessageRecord
from magi_chat_storage.outbound_delivery import insert_outbound_deliveries
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.delivery.routing import DeliveryPlan
from magi.utils.runtime import RuntimePaths


async def _exercise_outcome(store, mode, *, published=False):
    original = (await create_turn(store)).message
    later = (await create_turn(store, turn="t2")).message
    messages = []
    ux_plan = {"assistant_surface_mode": mode}
    if mode == "reaction_only":
        ux_plan["reaction_emoji"] = "👌"
    else:
        segment = ChatMessageRecord(
            "partial", "s1", "t1", "u1", "assistant", "assistant_rhythm_segment", "partial",
            '{"rhythm":{"segment_index":0,"segment_count":2}}', True, True, 120, 3, None, None,
        )
        await store.append_message(segment)
        messages = [replace(
            segment, message_id="replacement", message_kind="assistant_final", content_text="Done",
            payload_json="{}", created_at_ms=200, sequence_no=4,
        )]

    version = await store.get_history_version("s1")
    outcome = dict(
        post_turn_source="conversation", messages=messages,
        attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
        ux_plan=ux_plan, response_mode=mode, started_at_ms=100, completed_at_ms=201,
    )
    wrong_owner = DeliveryPlan("s1", "u2", (EndpointRef("phone", "text", "owner"),))
    with pytest.raises(ValueError, match="owner"):
        await commit_first_delivery(store, turn_id="t1", **outcome, delivery_plan=wrong_owner)
    owner = ChatInputOwner("s1", "u1", ChatInputAttempt("t1", 0, 1))
    claim = ChatRunClaim(owner, "run-t1", 0)
    for stale_claim in (replace(claim, revision=1), replace(claim, run_id="other")):
        assert await store.commit_user_turn_assistant_outcome(claim=stale_claim, **outcome) is None
    for stale in (replace(owner, session_id="s2"), replace(owner, user_id="u2")):
        assert await store.commit_user_turn_assistant_outcome(claim=replace(claim, owner=stale), **outcome) is None
        failure = await store.finalize_user_turn_delivery_failure(
            owner=stale, user_message="failed", failure_stage="commit", error_type="RuntimeError", updated_at_ms=203,
        )
        assert not failure.applied
    assert (await store.get_message(original.message_id)).label is None
    if messages:
        assert (await store.get_message("partial")).is_visible
        assert await store.get_message("replacement") is None
    assert (await store.get_user_turn_delivery(turn_id="t1")).delivery_state == "admitted"
    assert await store.get_history_version("s1") == version

    if published:
        async with store.database.session() as db:
            await db.begin_write()
            await insert_outbound_deliveries(
                db, content=DeliveryContent("partial", message_id="partial"),
                plan=replace(wrong_owner, user_id="u1"), now_ms=202,
            )
            await db.commit()
        with pytest.raises(RuntimeError, match="outbound deliveries"):
            await store.commit_user_turn_assistant_outcome(
                claim=claim, **outcome,
            )
        assert (await store.get_message("partial")).is_visible
        assert await store.get_message("replacement") is None
        delivery, = await store.list_outbound_deliveries(message_id="partial")
        assert delivery.state == "pending"
        assert (await store.get_user_turn_delivery(turn_id="t1")).delivery_state == "admitted"
        assert await store.get_history_version("s1") == version
        return

    assert await store.commit_user_turn_assistant_outcome(
        claim=claim, **outcome,
    ) is not None
    assert await store.commit_user_turn_assistant_outcome(
        claim=claim, **outcome,
    ) is None
    assert (await store.get_turn("t1")).status == "completed"
    assert (await store.get_user_turn_delivery(turn_id="t1")).delivery_state == "terminal"
    assert await store.get_history_version("s1") == version + 1
    assert (await store.get_message(later.message_id)).label is None
    if messages:
        assert not (await store.get_message("partial")).is_visible
        assert (await store.get_message("replacement")).is_visible
    else:
        assert (await store.get_message(original.message_id)).label.text == "👌"


_CASES = [("reaction_only", False), ("final_only", False), ("final_only", True)]


@pytest.mark.parametrize(("mode", "published"), _CASES)
async def test_sqlite_reply_rollback_and_replay(tmp_path, mode, published):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    try:
        await _exercise_outcome(store, mode, published=published)
    finally:
        await store.shutdown()


@pytest.mark.parametrize(("mode", "published"), _CASES)
async def test_mysql_reply_rollback_and_replay(mysql_chat, mode, published):
    await _exercise_outcome(mysql_chat[0], mode, published=published)


async def _accept_controls(store, monkeypatch) -> None:
    from magi_chat_storage import run_inputs
    from magi_plugin_sdk.storage_models.chat_input import ChatInputControl

    async def admit(turn_id, command):
        await create_turn(store, turn=turn_id)
        assert await store.mark_user_turn_delivery_queued(
            turn_id=turn_id, delivery_attempt_no=0, command_id=command, updated_at_ms=111,
        )
        assert await store.mark_user_turn_delivery_admitted(
            turn_id=turn_id, delivery_attempt_no=0, command_id=command, updated_at_ms=112,
        )
        return ChatInputAttempt(turn_id, 0, command)

    root = await admit("root", 11)
    first = await admit("first", 12)
    second = await admit("second", 13)
    stop = await admit("stop", 14)
    replacement = await admit("replacement", 15)
    claim = ChatRunClaim(ChatInputOwner("s1", "u1", root), "live", 0)
    run = dict(claim=claim, updated_at_ms=201)
    cancel = dict(
        turn_id="root", expected_session_id="s1", expected_user_id="u1", run_id="live",
        run_revision=0, reason="user_cancel", updated_at_ms=202, expected_attempt=root,
    )
    assert await store.merge_admitted_run_inputs(**run, inputs=(first,)) is None
    assert (await store.get_user_turn_delivery(turn_id="first")).delivery_state == "admitted"
    assert await store.claim_admitted_run(claim=claim, updated_at_ms=200)
    claimed = await store.get_turn("root")
    for forged in (replace(claimed, run_disposition="message"), replace(claimed, status="queued")):
        await overwrite_stored_turn(store, forged)
        assert not await store.claim_admitted_run(claim=claim, updated_at_ms=200)
        assert await store.merge_admitted_run_inputs(**run, inputs=(first,)) is None
    await overwrite_stored_turn(store, claimed)
    for mismatch in (
        replace(claim, owner=replace(claim.owner, attempt=replace(root, runtime_command_id=21))),
        replace(claim, owner=replace(claim.owner, user_id="u2")),
        replace(claim, owner=replace(claim.owner, session_id="s2")),
        replace(claim, run_id="wrong"), replace(claim, revision=2),
    ):
        assert await store.merge_admitted_run_inputs(claim=mismatch, updated_at_ms=201, inputs=(first,)) is None
    assert not await store.merge_admitted_run_inputs(
        **run, inputs=(root, replace(first, delivery_attempt_no=1), replace(first, runtime_command_id=14)),
    )
    assert await store.cancel_user_turn_delivery_if_active(
        **cancel, control=ChatInputControl(replace(stop, runtime_command_id=21), "stop"),
    ) is None

    for stale in (None, first, replace(root, runtime_command_id=21), replace(root, delivery_attempt_no=1)):
        assert await store.cancel_user_turn_delivery_if_active(
            **(cancel | {"expected_attempt": stale}), control=ChatInputControl(stop, "stop"),
        ) is None
    original_close = run_inputs._close

    async def fail_after_first_write(db, **kwargs):
        await original_close(db, **kwargs)
        raise RuntimeError("transaction interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(run_inputs, "_close", fail_after_first_write)
        with pytest.raises(RuntimeError, match="transaction interrupted"):
            await store.merge_admitted_run_inputs(**run, inputs=(first, second))
        with pytest.raises(RuntimeError, match="transaction interrupted"):
            await store.cancel_user_turn_delivery_if_active(**cancel, control=ChatInputControl(stop, "stop"))
    for attempt in (root, first, second, stop):
        assert (await store.get_user_turn_delivery(turn_id=attempt.turn_id)).delivery_state == "admitted"
        assert (await store.get_turn(attempt.turn_id)).status in ("running", "queued")

    results = await asyncio.gather(*[
        store.merge_admitted_run_inputs(**run, inputs=(first, second, first)) for _ in range(2)
    ])
    assert sorted(len(items) for items in results) == [0, 2]
    merged = next(items for items in results if items)
    assert [item.turn.turn_id for item in merged] == ["first", "second"]
    for item in merged:
        assert item.content == "Turn on the living room light"
        assert item.turn.status == "merged" and item.turn.response_anchor_turn_id == "root"
        assert item.turn == await store.get_turn(item.turn.turn_id)
        assert item.turn.superseded_by_turn_id == "root"
        assert item.turn.supersession_reason == "merged"
        assert item.turn.completed_at_ms == 201
        assert (await store.get_user_turn_delivery(turn_id=item.turn.turn_id)).delivery_state == "terminal"

    outcome = await store.cancel_user_turn_delivery_if_active(**cancel, control=ChatInputControl(stop, "stop"))
    assert outcome.changed and outcome.turn == await store.get_turn("root")
    assert outcome.control_turn == await store.get_turn("stop")
    assert outcome.control_turn.superseded_by_turn_id == "root"
    assert outcome.turn.status == "cancelled" and outcome.control_turn.status == "merged"
    assert await store.cancel_user_turn_delivery_if_active(**cancel, control=ChatInputControl(stop, "stop")) is None
    assert await store.merge_admitted_run_inputs(**run, inputs=(replacement,)) is None
    repeated = await store.cancel_user_turn_delivery_if_active(
        **cancel, control=ChatInputControl(replacement, "replace"),
    )
    assert repeated.turn == outcome.turn and not repeated.changed and repeated.control_turn is None
    assert (await store.get_user_turn_delivery(turn_id="replacement")).delivery_state == "admitted"


async def test_sqlite_stop_and_followup_are_atomic(tmp_path, monkeypatch):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    try:
        await _accept_controls(store, monkeypatch)
    finally:
        await store.shutdown()


async def test_mysql_stop_and_followup_are_atomic(mysql_chat, monkeypatch):
    await _accept_controls(mysql_chat[0], monkeypatch)


async def _bind_root(store):
    await create_turn(store, turn="one")
    owner = ChatInputOwner("s1", "u1", ChatInputAttempt("one", 0, 101))
    async def claim(run_id="first", *, revision=0, expected=owner):
        return await store.claim_admitted_run(
            claim=ChatRunClaim(expected, run_id, revision), updated_at_ms=150,
        )

    assert not await claim()
    assert await store.mark_user_turn_delivery_admitted(
        turn_id="one", delivery_attempt_no=0, command_id=101, updated_at_ms=120,
    )
    for wrong in (
        replace(owner, user_id="other"), replace(owner, session_id="other"),
        replace(owner, attempt=ChatInputAttempt("one", 1, 101)), replace(owner, attempt=ChatInputAttempt("one", 0, 102)),
    ):
        assert not await claim(expected=wrong)
    first, second = await asyncio.gather(claim(), claim("other"))
    assert first != second
    winner = "first" if first else "other"
    assert await claim(winner)
    assert not await claim(winner, revision=1)
    turn = await store.get_turn("one")
    assert (turn.status, turn.run_id, turn.run_revision, turn.run_disposition) == ("running", winner, 0, "root")
    assert await store.prepare_user_turn_delivery_attempt(turn_id="one", expected_attempt_no=0, updated_at_ms=200)
    assert not await claim(winner)
    turn = await store.get_turn("one")
    assert turn.status == "queued" and turn.run_id is None
    assert await store.mark_user_turn_delivery_admitted(
        turn_id="one", delivery_attempt_no=1, command_id=103, updated_at_ms=230,
    )
    assert not await claim()
    next_owner = replace(owner, attempt=ChatInputAttempt("one", 1, 103))
    assert await claim("new", expected=next_owner)
    assert not (await store.finalize_user_turn_delivery_failure(
        owner=owner, user_message="Late", failure_stage="admit_context", error_type="Test", updated_at_ms=240,
    )).applied

    async def close():
        return await store.finalize_user_turn_delivery_failure(
            owner=next_owner, user_message="Failed", failure_stage="admit_context", error_type="Test", updated_at_ms=250,
        )

    accepted = await close()
    final = await store.get_turn("one")
    assert accepted.applied and accepted.closed_turn == final and accepted.failure_message_id
    again = await close()
    assert again.applied and again.closed_turn is None and again.failure_message_id is None
    assert final.status == "failed" and final.run_id == "new"
    assert not await claim("new", expected=next_owner)
    snapshot = await store.load_model_context(session_id="s1")
    outcomes = [item for item in snapshot.items if item.metadata.get("accepted_outcome")]
    assert len(outcomes) == 1 and outcomes[0].source == "runtime_outcome"


async def test_sqlite_run_is_bound_only_to_the_admitted_attempt(tmp_path):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    try:
        await _bind_root(store)
    finally:
        await store.shutdown()


async def test_mysql_run_is_bound_only_to_the_admitted_attempt(mysql_chat):
    await _bind_root(mysql_chat[0])


@pytest.mark.parametrize("invalid", ["run_id", "run_disposition", "run_revision", "empty_token", "empty_envelope"])
async def test_only_a_claim_can_bind_an_enqueued_turn(tmp_path, invalid):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    envelope = dict(
        source="api", session_id="s", user_id="u", turn_id="t", message="input", attachments=[], metadata={},
        runtime_namespace="desktop",
    )
    kwargs = dict(
        session_id="s", user_id="u", turn_id="t", message_text="input", created_at_ms=100,
        runtime_envelope=envelope, request_fingerprint="request",
    )
    try:
        if invalid in {"empty_token", "empty_envelope"}:
            kwargs.update({"request_fingerprint": "   "} if invalid == "empty_token" else {"runtime_envelope": {}})
            with pytest.raises(ValueError):
                await store.create_user_turn_once(**kwargs)
        else:
            kwargs[invalid] = {"run_id": "forged", "run_disposition": "root", "run_revision": 1}[invalid]
            with pytest.raises(TypeError, match=invalid):
                await store.create_user_turn_once(**kwargs)
        assert await store.get_turn("t") is None
        assert await store.get_user_turn_delivery(turn_id="t") is None
    finally:
        await store.shutdown()


async def _exercise_opening(store):
    existing = (await create_turn(store)).message
    previous = await store.get_turn("t1")
    await store.upsert_session(ChatSessionRecord(
        session_id="greetings", user_id="visitor", title="", title_overridden=False, summary="",
        created_at_ms=1, updated_at_ms=1, last_message_at_ms=None, last_user_message_at_ms=None,
        last_message_preview="", last_user_message_preview="", message_count=0,
        archived_at_ms=None, deleted_at_ms=None,
    ))

    async def open_session(turn_id, message_id, user="visitor"):
        return await store.commit_bootstrap_opening(
            session_id="greetings", user_id=user, turn_id=turn_id, message_id=message_id,
            content="Welcome", created_at_ms=10,
        )

    assert await open_session("wrong", "foreign", "other") is None
    assert await open_session("t1", "shadow") is None
    with pytest.raises(PersistenceConflictError):
        await open_session("conflict", existing.message_id)
    assert await store.get_turn("conflict") is None
    assert await store.get_turn("t1") == previous
    assert await store.get_message(existing.message_id) == existing
    assert await store.get_history_version("greetings") == 0

    results = await asyncio.gather(open_session("hello", "a"), open_session("hi", "b"))
    opening, = (row for row in results if row is not None)
    assert opening.sequence_no == 1
    assert (await store.get_turn(opening.turn_id)).status == "completed"
    assert await store.get_turn("hi" if opening.turn_id == "hello" else "hello") is None
    assert await open_session("again", "c") is None
    assert await store.get_history_version("greetings") == 1
    assert await store.list_messages(session_id="greetings") == [opening]
    assert await store.list_ready_post_turn_outcomes() == []
    lease, = await store.claim_assistant_memory_projections(limit=10, lease_seconds=10, now_ms=1_000)
    assert lease.projection.canonical_message_id == opening.message_id
    assert lease.projection.turn_id == opening.turn_id


async def test_sqlite_only_one_opening_is_accepted(tmp_path):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    try:
        await _exercise_opening(store)
    finally:
        await store.shutdown()


async def test_mysql_only_one_opening_is_accepted(mysql_chat):
    await _exercise_opening(mysql_chat[0])
