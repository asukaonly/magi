from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from magi.api.routers import delivery
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.core.device_models import CapabilityIdentity
from magi.events.plugin_ingress import PluginIngressHandlerRegistration, PluginIngressRegistry
from magi.runtime_trace import RuntimeTraceStore


CONNECTION = "conn_" + "1" * 32
EPOCH = str(uuid4())


class Handler:
    async def handle_event(self, event, payload):
        pass


@pytest.mark.asyncio
async def test_committed_restore_retires_old_inbox_work_before_recovering_claims(receiver):
    client, store, _ = receiver
    old = batch(event())
    await client.post("/api/delivery/events", json=old)
    claimed = await store.claim_next_plugin_ingress_event(consumer_name="crashed")
    new = batch(event(stream="new", value="after restore"))
    await client.post("/api/delivery/events", json=new)
    await store.recover_background_delivery_claims(data_epoch=new["data_epoch"])
    assert await store.get_plugin_ingress_event(claimed.event_id) is None
    current = await store.claim_next_plugin_ingress_event(consumer_name="new worker")
    assert json.loads(current.payload_json) == {"value": "after restore"}
    assert await store.claim_next_plugin_ingress_event(consumer_name="new worker") is None


@pytest.mark.asyncio
async def test_restore_verification_holds_inbox_without_discarding_rollback_work(
    receiver, monkeypatch
):
    from unittest.mock import AsyncMock
    from magi.bootstrap.context import RuntimeBootstrapContext
    from magi.events.lifecycle import PluginIngressProcessorModule

    client, store, registry = receiver
    body = batch(event())
    await client.post("/api/delivery/events", json=body)
    context = RuntimeBootstrapContext()
    context.runtime_trace.store = store
    processor = PluginIngressProcessorModule(
        context,
        global_clear_pending=AsyncMock(return_value=False),
        registry=registry,
        connection_store=SimpleNamespace(ingress_epoch=lambda cid: EPOCH),
        poll_interval_seconds=0.01,
    )
    monkeypatch.setenv("MAGI_MEMORY_RESTORE_OPERATION_ID", str(uuid4()))
    await processor.init()
    assert processor._task is None and not processor._delivery_registry.ready
    assert (await store.background_delivery_status())["pending"] == 1
    # A failed restore returns to the old committed epoch, keeping its accepted work.
    monkeypatch.delenv("MAGI_MEMORY_RESTORE_OPERATION_ID")
    monkeypatch.setenv("MAGI_DATA_EPOCH", body["data_epoch"])
    await processor.init()
    try:
        for _ in range(100):
            if (await store.background_delivery_status())["pending"] == 0:
                break
            await asyncio.sleep(0.01)
        assert (await store.background_delivery_status()) == {"pending": 0, "failed": 0, "streams": [], "truncated": False}
    finally:
        await processor.shutdown()


def event(stream="photos", sequence=1, value="photo"):
    return {
        "event_id": str(uuid4()),
        "stream": stream,
        "sequence": sequence,
        "occurred_at_ms": 1,
        "payload": {
            "kind": "plugin_event",
            "connection_id": CONNECTION, "connection_epoch": EPOCH,
            "plugin_target": "photos",
            "event_type": "observed.v1",
            "data": {"value": value},
        },
    }


def batch(*events):
    return {
        "server_id": str(uuid4()),
        "data_epoch": str(uuid4()),
        "producer_id": str(uuid4()),
        "events": list(events),
    }


@pytest.fixture
async def receiver(tmp_path, monkeypatch):
    store = RuntimeTraceStore(db_path=str(tmp_path / "runtime_trace.db"))
    await store.initialize()
    registry = PluginIngressRegistry()
    registry.ready = True
    registry.register(CONNECTION, EPOCH, [PluginIngressHandlerRegistration(
        "photos", "observed.v1", Handler(), replay_safe=True
    )])
    monkeypatch.setattr(
        delivery,
        "get_container",
        lambda: SimpleNamespace(
            runtime_trace_store=lambda: store, plugin_ingress_registry=lambda: registry,
            plugin_manager=lambda: SimpleNamespace(connection_store=SimpleNamespace(ingress_epoch=lambda cid: EPOCH)),
        ),
    )
    app = FastAPI()
    app.include_router(
        _build_public_router(delivery.delivery_router, _PUBLIC_ROUTE_METHODS["delivery"]),
        prefix="/api/delivery",
    )
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test", headers={"x-magi-client-id": "device-a"}) as client:
        yield client, store, registry
    await store.shutdown()


@pytest.mark.asyncio
async def test_public_admission_replays_after_lost_ack_without_duplicate_work(receiver):
    client, store, _ = receiver
    body = batch(event())
    first = await client.post("/api/delivery/events", json=body)
    assert first.status_code == 200
    assert first.json()["receipts"][0]["status"] == "accepted"
    second = await client.post("/api/delivery/events", json=body)
    assert second.json() == first.json()
    claimed = await store.claim_next_plugin_ingress_event(consumer_name="test")
    assert json.loads(claimed.payload_json) == {"value": "photo"}
    assert await store.claim_next_plugin_ingress_event(consumer_name="test") is None
    await store.complete_plugin_ingress_event(claimed.event_id)
    third = await client.post("/api/delivery/events", json=body)
    assert third.json() == first.json()
    assert await store.claim_next_plugin_ingress_event(consumer_name="test") is None


@pytest.mark.asyncio
async def test_partial_rejection_identity_conflict_and_sequence_checks(receiver):
    client, store, _ = receiver
    bad = event("unsupported")
    bad["payload"]["event_type"] = "unknown"
    body = batch(event(), bad)
    response = (await client.post("/api/delivery/events", json=body)).json()
    assert [r["status"] for r in response["receipts"]] == ["accepted", "rejected"]
    modified = deepcopy(body)
    modified["events"][0]["payload"]["data"]["value"] = "changed"
    assert (await client.post("/api/delivery/events", json=modified)).json()["receipts"][0][
        "code"
    ] == "event_identity_conflict"
    modified["events"][0] = event(sequence=1)
    assert (await client.post("/api/delivery/events", json=modified)).json()["receipts"][0][
        "code"
    ] == "stream_sequence_conflict"
    assert (await client.get("/api/delivery/status")).json()["pending"] == 1


@pytest.mark.asyncio
async def test_concurrent_replay_commits_one_receipt_and_one_work_item(receiver):
    client, store, _ = receiver
    body = batch(event())
    results = await asyncio.gather(
        *(client.post("/api/delivery/events", json=body) for _ in range(6))
    )
    assert all(
        r.status_code == 200 and r.json()["receipts"][0]["status"] == "accepted" for r in results
    )
    assert (await store.background_delivery_status())["pending"] == 1


@pytest.mark.asyncio
async def test_restart_retry_order_quarantine_and_clear(receiver):
    client, store, _ = receiver
    body = batch(event())
    await client.post("/api/delivery/events", json=body)
    first = await store.claim_next_plugin_ingress_event(consumer_name="crashed")
    body["events"] = [event(sequence=2), event(stream="music")]
    await client.post("/api/delivery/events", json=body)
    await store.recover_background_delivery_claims(data_epoch=body["data_epoch"])
    replay = await store.claim_next_plugin_ingress_event(consumer_name="restarted")
    assert replay.event_id == first.event_id
    await store.retry_background_delivery(replay.event_id)
    # The second photo is blocked, while an independent stream progresses.
    other = await store.claim_next_plugin_ingress_event(consumer_name="restarted")
    assert other.cursor_key == "music"
    await store.complete_plugin_ingress_event(other.event_id)
    assert await store.claim_next_plugin_ingress_event(consumer_name="restarted") is None
    for _ in range(9):
        await store.retry_background_delivery(first.event_id)
    assert (await store.background_delivery_status())["failed"] == 1
    assert (await client.post("/api/delivery/retry", json={})).status_code == 200
    assert (
        await store.claim_next_plugin_ingress_event(consumer_name="restarted")
    ).event_id == first.event_id
    async with store.plugin_ingress_global_clear_boundary():
        pass
    assert (await store.background_delivery_status()) == {"pending": 0, "failed": 0, "streams": [], "truncated": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["empty", "duplicate", "unknown", "large", "command"])
async def test_invalid_batches_never_enter_the_queue(receiver, change):
    client, store, _ = receiver
    body = batch(event())
    if change == "empty":
        body["events"] = []
    elif change == "duplicate":
        body["events"].append(body["events"][0])
    elif change == "unknown":
        body["secret"] = "no"
    elif change == "large":
        body["events"][0]["payload"]["data"] = {"value": "x" * 65536}
    else:
        body["events"][0]["payload"] = {"kind": "execute_tool", "command": "delete"}
    assert (await client.post("/api/delivery/events", json=body)).status_code == 422
    assert (await store.background_delivery_status())["pending"] == 0


@pytest.mark.asyncio
async def test_processor_readiness_and_storage_failure_do_not_ack(receiver, monkeypatch):
    client, store, registry = receiver
    body = batch(event())
    registry.ready = False
    assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0][
        "status"
    ] == "retry"
    registry.ready = True
    from magi.core.persistence_errors import PersistenceUnavailableError
    from unittest.mock import AsyncMock

    monkeypatch.setattr(
        store,
        "accept_background_event",
        AsyncMock(side_effect=PersistenceUnavailableError("Storage unavailable")),
    )
    result = (await client.post("/api/delivery/events", json=body)).json()["receipts"][0]
    assert result["status"] == "retry" and result["code"] == "storage_unavailable"


async def test_actual_receipt_storage_failure_remains_retryable(receiver):
    import sqlite3
    client, store, _ = receiver
    with sqlite3.connect(store.db_path) as connection:
        connection.execute("DROP TABLE background_delivery_receipts")
    result = (await client.post("/api/delivery/events", json=batch(event()))).json()["receipts"][0]
    assert result["status"] == "retry" and result["code"] == "storage_unavailable"
    assert (await store.background_delivery_status())["pending"] == 0


@pytest.mark.asyncio
async def test_notification_read_ack_requires_durable_exact_id_transition(
    receiver, monkeypatch, tmp_path
):
    from magi.core.persistence_errors import PersistenceUnavailableError
    from unittest.mock import Mock
    from magi.notifications.store import NotificationStore, NotificationRow

    client, _, _ = receiver
    path = tmp_path / "notifications.db"
    notifications = NotificationStore(path)
    notifications.ensure_schema()
    target = notifications.insert(
        NotificationRow(
            user_id="local_user", kind="task", dedupe_key="target", title="Target", body="Target"
        )
    )
    sibling = notifications.insert(
        NotificationRow(
            user_id="local_user", kind="task", dedupe_key="sibling", title="Sibling", body="Sibling"
        )
    )
    original = notifications.get(target)
    monkeypatch.setattr(delivery, "get_notification_store", lambda: notifications)
    body = batch(event())
    body["events"][0]["payload"] = {"kind": "notification_read", "notification_id": target}
    write = notifications.mark_read
    failure = Mock(side_effect=PersistenceUnavailableError("Storage unavailable"))
    monkeypatch.setattr(notifications, "mark_read", failure)
    assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0][
        "status"
    ] == "retry"
    failure.assert_called_once_with([target])
    assert NotificationStore(path).get(target) == original
    monkeypatch.setattr(notifications, "mark_read", write)
    monkeypatch.setattr("magi.notifications.store._now_ms", lambda: 2000)
    assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0][
        "status"
    ] == "accepted"
    read = NotificationStore(path).get(target)
    assert (read.status, read.read_at_ms) == ("read", 2000)
    monkeypatch.setattr("magi.notifications.store._now_ms", lambda: 3000)
    assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0][
        "status"
    ] == "accepted"
    assert NotificationStore(path).get(target) == read
    assert NotificationStore(path).get(sibling).status == "unread"


@pytest.mark.asyncio
async def test_authenticated_devices_cannot_collide_in_a_producer_stream(receiver):
    client, store, _ = receiver
    body = batch(event())
    for device in ("device-a", "device-b"):
        response = await client.post("/api/delivery/events", json=body, headers={"x-magi-client-id": device})
        assert response.json()["receipts"][0]["status"] == "accepted"
    assert (await store.background_delivery_status())["pending"] == 2


@pytest.mark.asyncio
async def test_clear_fences_unsent_events_and_keeps_other_connection_work(receiver, monkeypatch):
    client, store, registry = receiver
    first = batch(event())
    await client.post("/api/delivery/events", json=first)
    other_connection = "conn_" + "2" * 32
    registry.register(
        other_connection,
        EPOCH,
        [PluginIngressHandlerRegistration("photos", "observed.v1", Handler(), replay_safe=True)],
    )
    sibling = event(stream="other-account", value="preserve")
    sibling["payload"]["connection_id"] = other_connection
    sibling_batch = {**first, "events": [sibling]}
    assert (await client.post("/api/delivery/events", json=sibling_batch)).json()["receipts"][0][
        "status"
    ] == "accepted"
    epoch = str(uuid4())
    connection_store = delivery.get_container().plugin_manager().connection_store
    monkeypatch.setattr(
        delivery,
        "get_container",
        lambda: SimpleNamespace(
            runtime_trace_store=lambda: store,
            plugin_ingress_registry=lambda: registry,
            plugin_manager=lambda: SimpleNamespace(connection_store=connection_store),
        ),
    )
    connection_store.ingress_epoch = lambda cid: epoch if cid == CONNECTION else EPOCH
    await store.retire_connection_ingress(CONNECTION)
    replay = await client.post("/api/delivery/events", json=first)
    assert replay.json()["receipts"][0]["code"] == "connection_epoch_changed"
    assert (await store.background_delivery_status())["pending"] == 1
    assert (await client.get(f"/api/delivery/connections/{CONNECTION}")).json()[
        "connection_epoch"
    ] == epoch
    retained = await store.claim_next_plugin_ingress_event(consumer_name="survivor")
    assert retained.cursor_key == sibling["stream"]
    assert retained.connection_id == other_connection
    assert json.loads(retained.payload_json) == {"value": "preserve"}


@pytest.mark.asyncio
async def test_stream_watermark_compacts_receipts_without_reexecuting_old_positions(receiver):
    import sqlite3
    client, store, _ = receiver
    body = batch(event())
    old = deepcopy(body)
    for sequence in range(1, 31):
        body["events"] = [event(sequence=sequence)]
        assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0]["status"] == "accepted"
    with sqlite3.connect(store.db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM background_delivery_receipts").fetchone()[0] == 1
    assert (await client.post("/api/delivery/events", json=old)).json()["receipts"][0]["code"] == "stream_sequence_conflict"
    assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0]["status"] == "accepted"
    assert (await store.background_delivery_status())["pending"] == 30


@pytest.mark.asyncio
async def test_scoped_recovery_does_not_change_another_device_or_executing_record(receiver):
    client, store, _ = receiver
    body = batch(event())
    for device in ("device-a", "device-b"):
        await client.post("/api/delivery/events", json=body, headers={"x-magi-client-id": device})
    first = await store.claim_next_plugin_ingress_event(consumer_name="test")
    await store.fail_plugin_ingress_event(first.event_id, error_text="permission_required")
    state = (await client.get("/api/delivery/status")).json()
    row = next(r for r in state["streams"] if r["failed"])
    assert row["last_error"] == "permission_required"
    assert row["oldest_at_ms"] > 0 and "payload" not in row
    selection = {k: row[k] for k in ("producer_id", "connection_id", "stream")}
    assert (await client.post("/api/delivery/retry", json=selection)).status_code == 200
    claimed = await store.claim_next_plugin_ingress_event(consumer_name="test")
    assert claimed.event_id == first.event_id
    assert (await client.post("/api/delivery/discard", json=selection)).status_code == 200
    assert (await store.get_plugin_ingress_event(claimed.event_id)).status == "claimed"
    await store.fail_plugin_ingress_event(claimed.event_id, error_text="permission_required")
    await client.post("/api/delivery/discard", json=selection)
    assert await store.get_plugin_ingress_event(claimed.event_id) is None
    assert (await store.background_delivery_status())["pending"] == 1
    assert (await client.post("/api/delivery/events", json=body)).json()["receipts"][0]["status"] == "accepted"
    assert (await store.background_delivery_status())["pending"] == 1


@pytest.mark.asyncio
async def test_claims_serialize_connections_and_reserve_capacity_for_other_plugins(receiver):
    client, store, registry = receiver
    for n, target in ((1, "photos"), (2, "photos"), (3, "photos"), (4, "other")):
        cid = "conn_" + str(n) * 32
        if n != 1:
            registry.register(
                cid,
                EPOCH,
                [
                    PluginIngressHandlerRegistration(
                        target, "observed.v1", Handler(), replay_safe=True
                    )
                ],
            )
        item = event(stream=f"stream{n}")
        item["payload"].update(connection_id=cid, plugin_target=target)
        items = [item]
        if n == 1:
            same_connection = event(stream="first-connection-second-stream")
            items.append(same_connection)
        assert (await client.post("/api/delivery/events", json=batch(*items))).status_code == 200
    claims = [await store.claim_next_plugin_ingress_event(consumer_name="test") for _ in range(3)]
    assert [c.plugin_target for c in claims] == ["photos", "photos", "other"]
    assert await store.claim_next_plugin_ingress_event(consumer_name="test") is None
    assert len({claim.connection_id for claim in claims}) == 3
    assert same_connection["stream"] not in {claim.cursor_key for claim in claims}
    await store.complete_plugin_ingress_event(claims[0].event_id)
    remaining = []
    for _ in range(2):
        next_claim = await store.claim_next_plugin_ingress_event(consumer_name="test")
        remaining.append(next_claim)
        await store.complete_plugin_ingress_event(next_claim.event_id)
    assert {claim.connection_id for claim in remaining} == {CONNECTION, "conn_" + "3" * 32}
    assert same_connection["stream"] in {claim.cursor_key for claim in remaining}
    assert await store.claim_next_plugin_ingress_event(consumer_name="test") is None


@pytest.mark.asyncio
async def test_permanent_handler_error_is_quarantined_without_secret_text(receiver, monkeypatch):
    from unittest.mock import AsyncMock
    from magi.bootstrap.context import RuntimeBootstrapContext
    from magi.events.lifecycle import PluginIngressProcessorModule
    client, store, registry = receiver
    monkeypatch.setattr(Handler, "handle_event", AsyncMock(side_effect=PermissionError("private-credential-value")))
    body = batch(event())
    await client.post("/api/delivery/events", json=body)
    monkeypatch.setenv("MAGI_DATA_EPOCH", body["data_epoch"])
    context = RuntimeBootstrapContext()
    context.runtime_trace.store = store
    processor = PluginIngressProcessorModule(context, registry=registry, connection_store=SimpleNamespace(ingress_epoch=lambda cid: EPOCH),
        global_clear_pending=AsyncMock(return_value=False), poll_interval_seconds=0.01)
    await processor.init()
    try:
        for _ in range(100):
            status = await store.background_delivery_status()
            if status["failed"]:
                break
            await asyncio.sleep(0.01)
        assert status["failed"] == 1
        assert status["streams"][0]["attempts"] == 0
        assert status["streams"][0]["last_error"] == "permission_required"
        assert "private-credential-value" not in json.dumps(status)
    finally:
        await processor.shutdown()


@pytest.mark.asyncio
async def test_collector_routes_use_public_router_and_do_not_expose_center_settings(monkeypatch):
    from unittest.mock import AsyncMock
    capability = {'capability_id': 'git_activity.observe', 'protocol': 'source.change.v1', 'schema_id': 'git_activity.session', 'schema_version': 1, 'direction': 'observe', 'supports_resources': False, 'payload_schema': {'type': 'object'}}
    identity = {'capability_id': 'git_activity.observe', 'protocol': 'source.change.v1', 'schema_id': 'git_activity.session', 'schema_version': 1}
    scope = SimpleNamespace(metadata={"remote_collection": capability})
    store = SimpleNamespace(get=lambda _: SimpleNamespace(enabled=True, settings={"secret": "private"}),
                            ingress_epoch=lambda _: EPOCH, collector_binding=lambda *_: "device")
    manager = SimpleNamespace(connection_store=store, get_package=lambda _: SimpleNamespace(manifest=SimpleNamespace(version="0.3.2")))
    contributor = SimpleNamespace(claim_collector=AsyncMock())
    monkeypatch.setattr(delivery, "get_container", lambda: SimpleNamespace(plugin_manager=lambda: manager,
        source_registry=lambda: SimpleNamespace(resolve_source=lambda *_, **kwargs: ("git-activity", "source", None, scope)),
        source_scheduler_contrib=lambda: contributor))
    app = FastAPI()
    app.include_router(_build_public_router(delivery.delivery_router, _PUBLIC_ROUTE_METHODS["delivery"]), prefix="/api/delivery")
    async with AsyncClient(transport=ASGITransport(app), base_url="http://test", headers={"x-magi-client-id": "device", "x-magi-collector-source": "git_activity"}) as client:
        response = await client.get(f"/api/delivery/collector/{CONNECTION}")
        assert response.status_code == 200
        assert "private" not in response.text and "settings" not in response.text
        assert response.json()["capability"] == capability
        assert "plugin_version" not in response.text
        old = await client.post(f"/api/delivery/collector/{CONNECTION}", json={"plugin_id": "git-activity", "plugin_version": "0.3.2"})
        assert old.status_code == 422
        claim = {**identity, "connection_epoch": EPOCH}
        invalid = await client.post(f"/api/delivery/collector/{CONNECTION}", json={**claim, "schema_version": 2})
        assert invalid.status_code == 409
        stale = await client.post(f"/api/delivery/collector/{CONNECTION}", json={**claim, "connection_epoch": str(uuid4())})
        assert stale.status_code == 409
        contributor.claim_collector.assert_not_awaited()
        valid = await client.post(f"/api/delivery/collector/{CONNECTION}", json=claim)
        assert valid.status_code == 200
        contributor.claim_collector.assert_awaited_once_with(
            CONNECTION, "git_activity", "device", capability=CapabilityIdentity(**identity), connection_epoch=EPOCH,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, "schema", "payload", "owner", "resource", "plugin_target"])
async def test_observation_is_validated_and_routed_by_server(receiver, monkeypatch, fault):
    client, store, registry = receiver
    container = delivery.get_container()
    capability = {
        "capability_id": "notes.observe", "protocol": "source.change.v1",
        "schema_id": "notes.item", "schema_version": 1,
        "payload_schema": {"type": "object", "required": ["text"],
                           "properties": {"text": {"type": "string"}}, "additionalProperties": False},
    }
    connections = container.plugin_manager().connection_store
    connections.get = lambda _: SimpleNamespace(enabled=True, settings={})
    connections.collector_binding = lambda *_: "other" if fault == "owner" else "device-a"
    container.plugin_manager = lambda: SimpleNamespace(connection_store=connections)
    registry = PluginIngressRegistry()
    registry.ready = True
    container.plugin_ingress_registry = lambda: registry
    container.source_registry = lambda: SimpleNamespace(resolve_source=lambda *_a, **_k:
        ("notes-receiver", "notes.source", None, SimpleNamespace(metadata={"remote_collection": capability})))
    monkeypatch.setattr(delivery, "get_container", lambda: container)
    registry.register(CONNECTION, EPOCH, [PluginIngressHandlerRegistration(
        "notes-receiver", "source.change.v1", Handler(), replay_safe=True,
    )])
    item = event()
    item["payload"] = {
        "kind": "source_observation", "connection_id": CONNECTION, "connection_epoch": EPOCH,
        "source_type": "notes", **{key: capability[key] for key in CapabilityIdentity.model_fields},
        "change": {"object_id": "note:1", "version": "r1", "payload": {"text": "Portable note"}},
    }
    if fault == "schema":
        item["payload"]["schema_version"] = 2
    elif fault == "payload":
        item["payload"]["change"]["payload"] = {"text": 42}
    elif fault == "resource":
        item["payload"]["change"]["resources"] = [{"resource_id": "x", "connection_id": CONNECTION,
            "media_type": "text/plain", "size_bytes": 1, "version": "1"}]
    elif fault == "plugin_target":
        item["payload"]["plugin_target"] = "arbitrary-plugin"
    body = batch(item)
    response = await client.post("/api/delivery/events", json=body)
    if fault in {"resource", "plugin_target"}:
        assert response.status_code == 422
    else:
        assert response.status_code == 200
        receipt = response.json()["receipts"][0]
        assert receipt["code"] == {None: "accepted", "schema": "unsupported_schema",
                                   "payload": "invalid_observation", "owner": "collector_not_owner"}[fault]
    if fault is not None:
        assert (await store.background_delivery_status())["pending"] == 0
        return
    assert (await client.post("/api/delivery/events", json=body)).json() == response.json()
    claimed = await store.claim_next_plugin_ingress_event(consumer_name="test")
    assert claimed.plugin_target == "notes-receiver"
    assert claimed.source_type == "notes"
    assert json.loads(claimed.payload_json)["source_change"]["payload"] == {"text": "Portable note"}
    assert "plugin_version" not in claimed.payload_json
    assert await store.claim_next_plugin_ingress_event(consumer_name="test") is None

@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["consent", "delete", "disabled", "interval", "identity", "delete_payload"])
async def test_observations_require_live_consent_and_consistent_fields_before_admission(receiver, monkeypatch, fault):
    client, store, registry = receiver
    container = delivery.get_container()
    identity = dict(capability_id="agenda.observe", protocol="source.change.v1", schema_id="agenda.record", schema_version=1)
    metadata = {
        "default_settings": {"enabled": False, "processing_consent": False},
        "remote_collection": {**identity, "payload_schema": {
            "type": "object", "properties": {"id": {"type": "string"}, "start": {"type": "number"}, "end": {"type": "number"}},
            "x-magi-object-id": "id", "x-magi-interval": ["start", "end"],
        }},
    }
    settings = {"enabled": fault != "disabled", "processing_consent": fault not in {"consent", "delete"}}
    connections = SimpleNamespace(
        get=lambda _: SimpleNamespace(enabled=True, settings={"sources": {"agenda": settings}}),
        collector_binding=lambda *_: "device-a", ingress_epoch=lambda _: EPOCH,
    )
    container.plugin_manager = lambda: SimpleNamespace(connection_store=connections)
    container.source_registry = lambda: SimpleNamespace(resolve_source=lambda *_a, **_k:
        ("agenda", "agenda.source", None, SimpleNamespace(metadata=metadata)))
    monkeypatch.setattr(delivery, "get_container", lambda: container)
    registry = PluginIngressRegistry()
    registry.ready = True
    registry.register(CONNECTION, EPOCH, [PluginIngressHandlerRegistration("agenda", "source.change.v1", Handler(), replay_safe=True)])
    container.plugin_ingress_registry = lambda: registry
    item = event()
    change = {"object_id": "1", "version": "r1", "payload": {
        "id": "2" if fault == "identity" else "1", "start": 100, "end": 90 if fault == "interval" else 110,
    }}
    if fault.startswith("delete"):
        change["operation"] = "delete"
        if fault == "delete":
            del change["payload"]
    item["payload"] = {
        "kind": "source_observation", "connection_id": CONNECTION, "connection_epoch": EPOCH,
        "source_type": "agenda", **identity, "change": change,
    }
    response = await client.post("/api/delivery/events", json=batch(item))
    receipt = response.json()["receipts"][0]
    assert receipt["status"] == "rejected"
    if fault in {"consent", "delete", "disabled"}:
        assert receipt["code"] == "collection_not_allowed"
        scope = await client.get(f"/api/delivery/collector/{CONNECTION}", headers={"x-magi-collector-source": "agenda"})
        assert scope.status_code == 409
    else:
        assert receipt["code"] == "invalid_observation"
    assert (await store.background_delivery_status())["pending"] == 0
