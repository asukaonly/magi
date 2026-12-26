"""End-to-end integration test for the outreach layer.

Wires REAL: OutreachService + Governor + TargetResolver +
             DesktopTranscriptExecutor + ExternalChannelExecutor +
             real SQLite stores (OutreachOutboxStore, OutreachDeliveryLogStore).

Fakes only: chat store, chat read service, session mapper, channel router,
            and the compose step.
"""
from __future__ import annotations

import asyncio

import pytest
from types import SimpleNamespace

from magi.delivery.contracts import DeliveryFanoutResult
from magi_plugin_sdk.delivery import DeliveryReceipt

from magi.outreach.contracts import (
    OutreachIntent,
    OutreachIntentConflictError,
    OutreachKind,
    Urgency,
)
from magi.outreach.governor import Governor
from magi.outreach.target_resolver import TargetResolver
from .owner import approve, mapping, owner_reference
from magi.outreach.executor import DesktopTranscriptExecutor, ExternalChannelExecutor
from magi.outreach.service import OutreachService
from magi.outreach.stores import OutreachOutboxStore, OutreachDeliveryLogStore


class _Store:
    def __init__(self): self.appended = []
    async def next_sequence_no(self, *, session_id): return 1
    async def append_completion_message_once(self, record):
        self.appended.append(record)
        return record, True


class _ReadService:
    async def aget_session_summary(self, user_id, session_id):
        return SimpleNamespace(session_id=session_id)  # session valid


@pytest.fixture(autouse=True)
def verified_owner(monkeypatch):
    return approve(monkeypatch)


class _Mapper:
    def __init__(self, channel_type):
        self.row = mapping(channel_type)

    async def lookup_by_session(self, sid):
        return self.row


class _Router:
    def __init__(self): self.delivered = []
    async def fanout_deliver(self, *, content, targets):
        assert (targets[0].external_chat_id, targets[0].external_thread_id) == ("X1", "thread")
        self.delivered.append((content.text, targets[0].channel_type))
        return DeliveryFanoutResult(
            receipts=(
                DeliveryReceipt(
                    channel_id=targets[0].channel_type,
                    external_message_id="m",
                    delivered_at_ms=1, delivery_id=content.delivery_id, magi_session_id=targets[0].magi_session_id,
                ),
            )
        )


async def _say(intent): return f"[magi] {intent.facts}"


def _intent(urgency=Urgency.NORMAL, cid="c1"):
    return OutreachIntent(kind=OutreachKind.TASK_COMPLETED, user_id="local_user", origin_owner_ref=owner_reference(mapping()), origin_session_id="s1",
                          title="t", facts="3 flights found", correlation_id=cid,
                          completed_at_ms=1, urgency=urgency)


def _build(runtime_paths, mapper, router, hour):
    import datetime as _dt
    db = str(runtime_paths.channels_db_path)
    svc = OutreachService(
        compose=_say,
        target_resolver=TargetResolver(read_service_factory=lambda: _ReadService(), session_mapper=mapper),
        governor=Governor(delivery_log=OutreachDeliveryLogStore(db_path=db),
                          now_local=lambda: _dt.datetime(2026, 6, 2, hour, 0, 0)),
        desktop_executor=DesktopTranscriptExecutor(chat_store=_Store()),
        external_executor=ExternalChannelExecutor(delivery_router=router, receipts_store=None),
        outbox=OutreachOutboxStore(db_path=db),
        delivery_log=OutreachDeliveryLogStore(db_path=db),
    )
    return svc


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["telegram", "chat_sse"])
async def test_external_origin_pushes_personified_to_channel(runtime_paths_with_schema, origin):
    router = _Router()
    svc = _build(runtime_paths_with_schema, _Mapper(origin), router, hour=12)
    await svc.submit(_intent())
    assert router.delivered == (
        [("[magi] 3 flights found", "telegram")] if origin == "telegram" else []
    )
    [message] = svc._desktop._chat_store.appended
    assert message.session_id == "s1"
    assert message.content_text == "[magi] 3 flights found"
    assert message.role == "assistant"


@pytest.mark.asyncio
async def test_quiet_hours_defers_then_drain_delivers(runtime_paths_with_schema):
    import datetime as _dt

    router = _Router()
    # Quiet hours (02:00) -> submit defers to outbox, no push.
    svc = _build(runtime_paths_with_schema, _Mapper("telegram"), router, hour=2)
    await svc.submit(_intent(cid="c2"))
    assert router.delivered == []
    release_at_ms = int(_dt.datetime(2026, 6, 2, 8, 0, 0).timestamp() * 1000)
    outbox = OutreachOutboxStore(db_path=str(runtime_paths_with_schema.channels_db_path))
    [row] = await outbox.list_due(now_ms=release_at_ms)
    assert row["release_at_ms"] == release_at_ms
    assert row["correlation_id"] == "c2"
    # Make the governor permissive to isolate the outbox's due-time boundary.
    svc._governor = Governor(
        delivery_log=OutreachDeliveryLogStore(
            db_path=str(runtime_paths_with_schema.channels_db_path)
        ),
        now_local=lambda: _dt.datetime(2026, 6, 2, 8, 0, 0),
    )
    await svc.drain_due(now_ms=release_at_ms - 1)
    assert router.delivered == []
    await svc.drain_due(now_ms=release_at_ms)
    assert router.delivered == [("[magi] 3 flights found", "telegram")]

    assert await outbox.list_due(now_ms=release_at_ms) == []


@pytest.mark.asyncio
async def test_concurrent_duplicate_submit_delivers_external_once(
    runtime_paths_with_schema,
):
    router = _Router()
    service = _build(
        runtime_paths_with_schema,
        _Mapper("telegram"),
        router,
        hour=12,
    )

    await asyncio.gather(
        service.submit(_intent(cid="concurrent-1")),
        service.submit(_intent(cid="concurrent-1")),
    )

    assert router.delivered == [("[magi] 3 flights found", "telegram")]


@pytest.mark.asyncio
async def test_restart_duplicate_submit_reuses_terminal_external_identity(
    runtime_paths_with_schema,
):
    router = _Router()
    await _build(
        runtime_paths_with_schema,
        _Mapper("telegram"),
        router,
        hour=12,
    ).submit(_intent(cid="restart-1"))

    await _build(
        runtime_paths_with_schema,
        _Mapper("telegram"),
        router,
        hour=12,
    ).submit(_intent(cid="restart-1"))

    assert router.delivered == [("[magi] 3 flights found", "telegram")]


@pytest.mark.asyncio
async def test_duplicate_external_identity_rejects_changed_content(
    runtime_paths_with_schema,
):
    router = _Router()
    service = _build(
        runtime_paths_with_schema,
        _Mapper("telegram"),
        router,
        hour=12,
    )
    await service.submit(_intent(cid="conflict-1"))
    conflicting = OutreachIntent(
        kind=OutreachKind.TASK_COMPLETED,
        user_id="local_user", origin_owner_ref=owner_reference(mapping()),
        origin_session_id="s1",
        title="t",
        facts="different result",
        correlation_id="conflict-1",
        completed_at_ms=1,
    )

    with pytest.raises(
        OutreachIntentConflictError,
        match="reused with different content",
    ):
        await service.submit(conflicting)

    assert router.delivered == [("[magi] 3 flights found", "telegram")]


@pytest.mark.asyncio
async def test_new_mapping_cannot_move_a_completed_intent_to_another_channel(
    runtime_paths_with_schema,
):
    router = _Router()
    await _build(
        runtime_paths_with_schema,
        _Mapper("telegram"),
        router,
        hour=12,
    ).submit(_intent(cid="multi-channel-1"))
    await _build(
        runtime_paths_with_schema,
        _Mapper("weixin"),
        router,
        hour=12,
    ).submit(_intent(cid="multi-channel-1"))

    assert router.delivered == [
        ("[magi] 3 flights found", "telegram"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["before_claim", "deferred"])
async def test_receivers_rechecked_inside_delivery_boundary_and_after_restart(runtime_paths_with_schema, change):
    from contextlib import asynccontextmanager
    import sqlite3

    router, mapper = _Router(), _Mapper("telegram")
    svc = _build(runtime_paths_with_schema, mapper, router, hour=12 if change == "before_claim" else 2)

    @asynccontextmanager
    async def replace_binding():
        mapper.row = mapping(sender="second")
        yield

    if change == "before_claim":
        svc._delivery_boundary = replace_binding
    await svc.submit(_intent(cid="rebind"))
    if change == "deferred":
        mapper.row = mapping(sender="second")
        svc = _build(runtime_paths_with_schema, mapper, router, hour=12)
        await svc.drain_due(now_ms=2_000_000_000_000)
    assert router.delivered == []
    with sqlite3.connect(runtime_paths_with_schema.channels_db_path) as db:
        assert db.execute("SELECT status, intent_json FROM outreach_outbox").fetchall() == [("dropped", "{}")]


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["magi_session_id", "delivery_id", "channel_id", "external_message_id", "delivered_at_ms"])
async def test_unrelated_receipt_is_uncertain_and_never_delivered_again(runtime_paths_with_schema, mismatch):
    from dataclasses import replace
    import sqlite3
    from magi.outreach.executor import ExternalChannelDeliveryError

    class WrongReceipt(_Router):
        async def fanout_deliver(self, *, content, targets):
            assert content.delivery_id.startswith("outreach:")
            result = await super().fanout_deliver(content=content, targets=targets)
            wrong = {"external_message_id": " ", "delivered_at_ms": 0}.get(mismatch, "other")
            return DeliveryFanoutResult(receipts=(replace(result.receipts[0], **{mismatch: wrong}),))

    router = WrongReceipt()
    service = _build(runtime_paths_with_schema, _Mapper("telegram"), router, hour=12)
    intent = _intent(cid="wrong-receipt")
    with pytest.raises(ExternalChannelDeliveryError):
        await service.submit(intent)
    await service.submit(intent)
    await service.drain_due(now_ms=2_000_000_000_000)
    assert len(router.delivered) == 1
    with sqlite3.connect(runtime_paths_with_schema.channels_db_path) as db:
        assert db.execute("SELECT status,intent_json FROM outreach_outbox").fetchall() == [("uncertain", "{}")]
        assert db.execute("SELECT count(*) FROM outreach_delivery_log").fetchone() == (0,)


@pytest.mark.asyncio
async def test_slow_external_delivery_has_one_attempt_and_cleans_up(runtime_paths_with_schema, monkeypatch):
    import sqlite3

    calls = []
    cleaned = asyncio.Event()

    class SuspendedRouter(_Router):
        async def fanout_deliver(self, *, content, targets):
            calls.append(content.delivery_id)
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

    monkeypatch.setattr("magi.outreach.executor.SEND_TIMEOUT_SECONDS", 0.05)
    service = _build(runtime_paths_with_schema, _Mapper("telegram"), SuspendedRouter(), hour=12)
    intent = _intent(cid="unconfirmed")
    with pytest.raises(asyncio.TimeoutError):
        await service.submit(intent)
    assert cleaned.is_set()
    await service.submit(intent)
    await service.drain_due(now_ms=2_000_000_000_000)
    assert len(calls) == 1
    with sqlite3.connect(runtime_paths_with_schema.channels_db_path) as db:
        assert db.execute("SELECT status,intent_json FROM outreach_outbox").fetchall() == [("uncertain", "{}")]
