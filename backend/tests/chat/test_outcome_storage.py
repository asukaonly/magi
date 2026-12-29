"""The selected chat store owns the visible response and admission together."""

from dataclasses import replace

import pytest
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.endpoints import EndpointRef

from _shared.accepted_chat_outcome import commit_first_delivery
from _shared.db_schema import apply_chain_schema
from _shared.mysql_fixtures import create_turn, mysql_chat as mysql_chat
from magi.chat.contracts import ChatMessageRecord
from magi.chat.storage.outbound_delivery import insert_outbound_deliveries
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
        post_turn_source="conversation", turn_id="t1", messages=messages,
        attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
        ux_plan=ux_plan, response_mode=mode, started_at_ms=100, completed_at_ms=201,
    )
    wrong_owner = DeliveryPlan("s1", "u2", (EndpointRef("phone", "text", "owner"),))
    with pytest.raises(ValueError, match="owner"):
        await commit_first_delivery(store, **outcome, delivery_plan=wrong_owner)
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
                delivery_attempt_no=0, command_id=1, **outcome,
            )
        assert (await store.get_message("partial")).is_visible
        assert await store.get_message("replacement") is None
        delivery, = await store.list_outbound_deliveries(message_id="partial")
        assert delivery.state == "pending"
        assert (await store.get_user_turn_delivery(turn_id="t1")).delivery_state == "admitted"
        assert await store.get_history_version("s1") == version
        return

    assert await store.commit_user_turn_assistant_outcome(
        delivery_attempt_no=0, command_id=1, **outcome,
    ) is not None
    assert await store.commit_user_turn_assistant_outcome(
        delivery_attempt_no=0, command_id=1, **outcome,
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
