"""Bounded, authenticated background fact admission (epoch enforced by gateway)."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from ...core.container import get_container
from ...core.device_models import (
    CollectorClaim,
    CollectorScope,
    ObservationSchemaError,
    SourceObservation,
    collection_allowed,
    collection_capability,
    validate_observation,
)
from ...core.persistence_errors import PersistenceConflictError, PersistenceUnavailableError
from ...notifications.store import get_notification_store
from ...plugins.operation_execution import run_plugin_lifecycle_operation
from ...runtime_trace.contracts import PluginIngressEventRecord

Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PluginEvent(StrictModel):
    kind: Literal["plugin_event"]
    connection_id: Annotated[str, Field(pattern=r"^conn_[0-9a-f]{32}$")]
    connection_epoch: UUID
    plugin_target: Key
    event_type: Key
    data: dict[str, JsonValue]


class NotificationRead(StrictModel):
    kind: Literal["notification_read"]
    notification_id: Annotated[int, Field(strict=True, gt=0, le=2**53 - 1)]


class BackgroundEvent(StrictModel):
    event_id: UUID
    stream: Key
    sequence: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
    occurred_at_ms: Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]
    payload: Annotated[PluginEvent | NotificationRead | SourceObservation, Field(discriminator="kind")]

    @model_validator(mode="after")
    def bounded_payload(self) -> BackgroundEvent:
        if len(self.payload.model_dump_json().encode()) > 65536:
            raise ValueError("Background event exceeds size limit")
        return self


class DeliveryBatch(StrictModel):
    server_id: UUID
    data_epoch: UUID
    producer_id: UUID
    events: Annotated[list[BackgroundEvent], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def unique_events(self) -> DeliveryBatch:
        if len({e.event_id for e in self.events}) != len(self.events):
            raise ValueError("Duplicate event identity in batch")
        if len({e.stream for e in self.events}) != len(self.events):
            raise ValueError("Only one event per stream may be in flight")
        return self


ReceiptStatus = Literal["accepted", "retry", "rejected"]


class EventReceipt(StrictModel):
    event_id: UUID
    status: ReceiptStatus
    code: str


class DeliveryReceipt(StrictModel):
    server_id: UUID
    data_epoch: UUID
    receipts: list[EventReceipt]


delivery_router = APIRouter()


@delivery_router.post("/events", response_model=DeliveryReceipt)
async def deliver(
    batch: DeliveryBatch, x_magi_client_id: Annotated[str, Header(min_length=1)],
) -> DeliveryReceipt:
    """ACK each fact only after its durable admission or idempotent materialization."""
    container = get_container()
    store = container.runtime_trace_store()
    registry = container.plugin_ingress_registry()
    connections = container.plugin_manager().connection_store
    producer_id = f"{x_magi_client_id}:{batch.producer_id}"
    receipts = []
    for event in batch.events:
        code = "accepted"
        status: ReceiptStatus = "accepted"
        try:
            payload = event.payload
            if isinstance(payload, SourceObservation):
                resolved = container.source_registry().resolve_source(payload.source_type, connection_id=payload.connection_id)
                if resolved is None:
                    receipts.append(EventReceipt(event_id=event.event_id, status="retry", code="connection_unavailable"))
                    continue
                plugin_id, _, _, spec = resolved
                try:
                    connection = connections.get(payload.connection_id)
                except KeyError:
                    connection = None
                if connection is None or not collection_allowed(connection, payload.source_type, spec.metadata):
                    receipts.append(EventReceipt(event_id=event.event_id, status="rejected", code="collection_not_allowed"))
                    continue
                capability = collection_capability(spec.metadata)
                identity = payload.identity()
                if capability is None or capability.identity() != identity:
                    receipts.append(EventReceipt(event_id=event.event_id, status="rejected", code="unsupported_schema"))
                    continue
                if connections.collector_binding(payload.connection_id, payload.source_type) != x_magi_client_id:
                    receipts.append(EventReceipt(event_id=event.event_id, status="rejected", code="collector_not_owner"))
                    continue
                try:
                    validate_observation(capability, identity, payload.change)
                except (ValueError, ObservationSchemaError):
                    receipts.append(EventReceipt(event_id=event.event_id, status="rejected", code="invalid_observation"))
                    continue
                payload = PluginEvent(kind="plugin_event", connection_id=payload.connection_id,
                    connection_epoch=payload.connection_epoch, plugin_target=plugin_id, event_type=payload.protocol,
                    data={"source_type": payload.source_type, "capability": identity.model_dump(mode="json"),
                          "source_change": payload.change.model_dump(mode="json")})
            if isinstance(payload, NotificationRead):
                # Exact-ID, monotonic transition: replay cannot mark newer notifications read.
                await asyncio.to_thread(
                    get_notification_store().mark_read, [payload.notification_id]
                )
            elif not registry.ready:
                code, status = "processor_unavailable", "retry"
            else:
                try:
                    epoch = connections.ingress_epoch(payload.connection_id)
                except KeyError:
                    epoch = None
                if epoch != str(payload.connection_epoch):
                    code, status = "connection_epoch_changed", "rejected"
                else:
                    with registry.lease(
                        payload.connection_id, epoch, payload.plugin_target, payload.event_type
                    ) as registration:
                        if registration is None and not registry.connection_active(payload.connection_id):
                            code, status = "connection_unavailable", "retry"
                        else:
                            code = await store.accept_background_event(
                                allow_new=registration is not None and registration.replay_safe,
                                producer_id=producer_id,
                                data_epoch=str(batch.data_epoch),
                                event_id=str(event.event_id), stream=event.stream,
                                sequence=event.sequence,
                                record=PluginIngressEventRecord(
                                    event_id=0, source_kind="background_delivery", producer=producer_id,
                                    connection_id=payload.connection_id, connection_epoch=epoch,
                                    plugin_target=payload.plugin_target, event_type=payload.event_type,
                                    occurred_at_ms=event.occurred_at_ms,
                                    payload_json=json.dumps(payload.data, ensure_ascii=False),
                                    source_type=event.payload.source_type if isinstance(event.payload, SourceObservation) else None,
                                ),
                            )
                            status = "accepted" if code == "accepted" else "retry" if code in {"inbox_full", "receipt_capacity"} else "rejected"
        except (PersistenceConflictError, PersistenceUnavailableError):
            code, status = "storage_unavailable", "retry"
        receipts.append(EventReceipt(event_id=event.event_id, status=status, code=code))
    return DeliveryReceipt(
        server_id=batch.server_id, data_epoch=batch.data_epoch, receipts=receipts
    )


@delivery_router.get("/connections/{connection_id}")
async def connection_delivery_scope(connection_id: str) -> dict[str, str]:
    """Producers capture this scope when collecting, never while retrying old facts."""
    try:
        epoch = get_container().plugin_manager().connection_store.ingress_epoch(connection_id)
    except KeyError as exc:
        raise HTTPException(404, "Plugin connection does not exist") from exc
    return {"connection_id": connection_id, "connection_epoch": epoch}


@delivery_router.get("/status")
async def delivery_status() -> dict[str, JsonValue]:
    return await get_container().runtime_trace_store().background_delivery_status()


class DeliverySelection(StrictModel):
    connection_id: Key | None = None
    producer_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    stream: Key | None = None


@delivery_router.post("/retry")
async def retry_delivery(selection: DeliverySelection) -> dict[str, bool]:
    await get_container().runtime_trace_store().retry_failed_background_deliveries(**selection.model_dump())
    return {"ok": True}


@delivery_router.post("/discard")
async def discard_delivery(selection: DeliverySelection) -> dict[str, bool]:
    if not all((selection.connection_id, selection.producer_id, selection.stream)):
        raise HTTPException(422, "Discard requires an exact device, connection and stream")
    await get_container().runtime_trace_store().discard_background_stream(**selection.model_dump())
    return {"ok": True}


@delivery_router.get("/collector/{connection_id}", response_model=CollectorScope)
async def collector_scope(
    connection_id: str, x_magi_collector_source: Annotated[str, Header(min_length=1)],
) -> CollectorScope:
    """Expose only the source protocol and generations, never center settings or secrets."""
    def read() -> CollectorScope:
        container = get_container()
        manager = container.plugin_manager()
        try:
            connection = manager.connection_store.get(connection_id)
        except KeyError as exc:
            raise HTTPException(404, "Plugin connection does not exist") from exc
        resolved = container.source_registry().resolve_source(x_magi_collector_source, connection_id=connection_id)
        if resolved is None or not connection.enabled:
            raise HTTPException(409, "Enable the source connection on the center first")
        plugin_id, _, _, spec = resolved
        if not collection_allowed(connection, x_magi_collector_source, spec.metadata):
            raise HTTPException(409, "Device collection is not enabled for this source")
        capability = collection_capability(spec.metadata)
        if capability is None:
            raise HTTPException(409, "This source does not support remote collection")
        package = manager.get_package(plugin_id)
        if package is None:
            raise HTTPException(409, "Source package is unavailable")
        return CollectorScope(connection_id=connection_id, connection_epoch=UUID(manager.connection_store.ingress_epoch(connection_id)),
                source_type=x_magi_collector_source, capability=capability,
                claimed_by=manager.connection_store.collector_binding(connection_id, x_magi_collector_source))

    return await run_plugin_lifecycle_operation(read)


@delivery_router.post("/collector/{connection_id}", response_model=CollectorScope)
async def claim_collector(
    connection_id: str, claim: CollectorClaim,
    x_magi_client_id: Annotated[str, Header(min_length=1)],
    x_magi_collector_source: Annotated[str, Header(min_length=1)],
) -> CollectorScope:
    scope = await collector_scope(connection_id, x_magi_collector_source)
    if scope.capability.identity() != claim.identity() or scope.connection_epoch != claim.connection_epoch:
        raise HTTPException(409, "Device capability or observation schema does not match")
    try:
        await get_container().source_scheduler_contrib().claim_collector(
            connection_id, x_magi_collector_source, x_magi_client_id,
            capability=claim.identity(), connection_epoch=str(claim.connection_epoch),
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(409, str(exc)) from exc
    scope.claimed_by = x_magi_client_id
    return scope


class CollectorRelease(StrictModel):
    source_type: Key


@delivery_router.post("/collector/{connection_id}/release")
async def release_collector(connection_id: str, release: CollectorRelease) -> dict[str, bool]:
    """Admin-only: return collection to the center after revoking the device credential."""
    await get_container().source_scheduler_contrib().claim_collector(connection_id, release.source_type, None)
    return {"ok": True}
