"""One missing receipt must not authorize later segments for that endpoint."""

from dataclasses import replace

import pytest
from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt
from magi_plugin_sdk.endpoints import EndpointRef

from _shared.db_schema import apply_chain_schema
from _shared.mysql_fixtures import create_turn, mysql_chat as mysql_chat
from magi.chat.contracts import ChatMessageRecord
from magi.chat.storage.outbound_delivery import insert_outbound_deliveries
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.delivery.routing import DeliveryPlan
from magi.utils.runtime import RuntimePaths


async def _segments(store):
    await create_turn(store)
    targets = tuple(EndpointRef("account", "chat", "group", thread) for thread in ("Red", "red"))
    plan = DeliveryPlan("s1", "u1", targets)
    for index, name in enumerate(("first", "last")):
        message = ChatMessageRecord(
            name, "s1", "t1", "u1", "assistant", "assistant_rhythm_segment", name,
            '{"rhythm":{"segment_index":%d,"segment_count":2}}' % index, True, True, 120 + index, 2 + index, None, None,
        )
        await store.append_message(message)
        async with store.database.session() as db:
            await db.begin_write()
            await insert_outbound_deliveries(
                db, content=DeliveryContent(name, message_id=name), plan=plan, now_ms=130,
                lifetime_ms=100 if index == 0 else 1000,
            )
            await db.commit()


def _receipt(item):
    return DeliveryReceipt(item.endpoint.registry_key, "external-id", 203, item.session_id, item.delivery_id)


async def _check_sequence(store, state):
    await _segments(store)
    head = await store.claim_outbound_delivery(now_ms=200, message_id="first")
    assert head is not None
    assert not await store.begin_outbound_attempt(replace(head, user_id="other"), retry_safe=False, now_ms=201)
    assert await store.begin_outbound_attempt(head, retry_safe=False, now_ms=201)
    assert await store.settle_outbound_delivery(head, state="succeeded", receipt=_receipt(head), now_ms=203)
    if state != "expired":
        blocked = await store.claim_outbound_delivery(now_ms=204, message_id="first")
        assert blocked is not None and blocked.endpoint != head.endpoint
        assert await store.begin_outbound_attempt(blocked, retry_safe=False, now_ms=205)
        if state == "wrong_receipt":
            for bad in (
                _receipt(head), replace(_receipt(blocked), channel_id="other"),
                replace(_receipt(blocked), magi_session_id="other"), replace(_receipt(blocked), delivery_id=None),
            ):
                assert not await store.settle_outbound_delivery(blocked, state="succeeded", receipt=bad, now_ms=206)
            assert not await store.settle_outbound_delivery(
                replace(blocked, endpoint=head.endpoint), state="succeeded", receipt=_receipt(blocked), now_ms=206,
            )
            state = "failed"
        assert await store.settle_outbound_delivery(blocked, state=state, now_ms=207)
    tail = await store.claim_outbound_delivery(now_ms=240, message_id="last")
    assert tail is not None and tail.endpoint == head.endpoint
    assert await store.claim_outbound_delivery(now_ms=241, message_id="last") is None
    tails = await store.list_outbound_deliveries(message_id="last")
    retired, = [item for item in tails if item.endpoint != head.endpoint]
    assert retired.state == "cancelled" and not retired.content.text and retired.attempt_count == 0
    rows = await store.list_outbound_deliveries(message_id="first")
    assert {row.state for row in rows} == {"succeeded", state}


_STATES = ["failed", "expired", "cancelled", "uncertain", "wrong_receipt"]


@pytest.mark.parametrize("state", _STATES)
async def test_sqlite_segment_order(tmp_path, state):
    paths = RuntimePaths(base_dir=tmp_path)
    apply_chain_schema("chat", paths.chat_db_path)
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    try:
        await _check_sequence(store, state)
    finally:
        await store.shutdown()


@pytest.mark.parametrize("state", _STATES)
async def test_mysql_segment_order(mysql_chat, state):
    await _check_sequence(mysql_chat[0], state)
