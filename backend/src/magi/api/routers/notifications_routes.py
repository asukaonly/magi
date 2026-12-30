"""HTTP API for the notification center (durable user_notifications)."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel

from magi.api.data_epoch import check_expected_data_epoch
from magi.notifications.service import NotificationService
from magi.notifications.actions import NotificationTarget, notification_target
from magi.identity.defaults import CANONICAL_LOCAL_USER
from magi.memory.l2.assertions.conflict_notification_display import (
    current_profile_conflicts, notification_conflict_version, profile_conflict_title,
    render_profile_conflict_notifications,
)
from magi.memory.l2.assertions.conflict_notifications import materialize_shadow_conflict_notifications
from magi.memory.l2.corrections.service import MemoryCorrectionConflictError
from magi.memory.l2.profile_protection import is_private_trait
from magi.memory.l2.retrieval.shadow_conflicts import ShadowConflictPair
from .memory.helpers import CANONICAL_SELF_ENTITY_ID

if TYPE_CHECKING:
    from magi.memory.unified_store import UnifiedMemoryStore

_USER_ID = str(CANONICAL_LOCAL_USER)


class NotificationItemModel(BaseModel):
    id: int
    kind: str
    dedupe_key: str
    title: str
    body: str
    payload: dict
    status: str
    created_at_ms: int
    read_at_ms: Optional[int] = None
    target: NotificationTarget | None = None


class ListResponse(BaseModel):
    items: list[NotificationItemModel]
    unread_count: int
    total: int


class MarkReadRequest(BaseModel):
    ids: list[int] | None = None
    all: bool = False


class ResolveConflictRequest(BaseModel):
    action: Literal["confirm", "reject", "restore"]


class ResolveConflictResponse(BaseModel):
    status: str
    action: str
    resolved: bool


def build_default_notifications_router(
    *,
    service_dep: Callable[[], NotificationService],
    unified_memory_dep: Callable[[], UnifiedMemoryStore | None] | None = None,
    profile_conflict_suppression_dep: "Callable[[], Awaitable[bool]] | None" = None,
) -> APIRouter:
    router = APIRouter()
    router.add_api_route(
        "/notifications",
        _list_notifications_endpoint(
            service_dep,
            profile_conflict_suppression_dep,
            unified_memory_dep,
        ),
        methods=["GET"],
        response_model=ListResponse,
    )
    router.add_api_route(
        "/notifications/{notification_id}",
        _get_notification_endpoint(service_dep, profile_conflict_suppression_dep, unified_memory_dep), methods=["GET"], response_model=NotificationItemModel,
    )
    router.add_api_route(
        "/notifications/mark-read",
        _mark_read_endpoint(service_dep),
        dependencies=[Depends(check_expected_data_epoch)],
        methods=["POST"],
    )
    router.add_api_route(
        "/notifications/dismiss-all",
        _dismiss_all_endpoint(service_dep),
        dependencies=[Depends(check_expected_data_epoch)],
        methods=["POST"],
    )
    router.add_api_route(
        "/notifications/{notification_id}/dismiss",
        _dismiss_endpoint(service_dep),
        dependencies=[Depends(check_expected_data_epoch)],
        methods=["POST"],
    )
    router.add_api_route(
        "/notifications/{notification_id}/action",
        _action_endpoint(service_dep),
        methods=["POST"],
    )
    router.add_api_route(
        "/notifications/{notification_id}/resolve-conflict",
        _resolve_conflict_endpoint(service_dep, unified_memory_dep, profile_conflict_suppression_dep),
        methods=["POST"],
        response_model=ResolveConflictResponse,
    )
    return router


def _list_notifications_endpoint(
    service_dep: Callable[[], NotificationService],
    profile_conflict_suppression_dep: "Callable[[], Awaitable[bool]] | None",
    unified_memory_dep: Callable[[], UnifiedMemoryStore | None] | None,
):
    async def list_notifications(
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        profile_conflicts_only: bool = Query(default=False),
        deferred: bool = Query(default=False),
    ) -> ListResponse:
        suppress_profile_conflicts = (
            await profile_conflict_suppression_dep()
            if profile_conflict_suppression_dep is not None
            else False
        )
        if deferred and not profile_conflicts_only:
            raise HTTPException(status_code=400, detail="Deferred items are only available for profile conflicts")
        service = service_dep()
        memory = None if suppress_profile_conflicts else (unified_memory_dep or _default_unified_memory_dep)()
        store = memory.l2 if memory else None
        subject_id = CANONICAL_SELF_ENTITY_ID
        if store is not None:
            await materialize_shadow_conflict_notifications(
                store, service, user_id=_USER_ID, entity_id=subject_id,
            )
        # Validate before pagination. Resolutions from chat or another client must
        # disappear from both the active queue and its count in the same read.
        result = await asyncio.to_thread(
            service.list, _USER_ID, limit=None, deferred=deferred,
            exclude_profile_conflicts=suppress_profile_conflicts,
            profile_conflicts_only=profile_conflicts_only,
        )
        items = [_notification_item_model(row) for row in result["items"]]
        conflicts = [item for item in items if item.payload.get("conflict_type") == "profile_conflict"]
        pairs = await current_profile_conflicts(store, [item.payload for item in conflicts], entity_id=subject_id)
        visible: dict[int, ShadowConflictPair] = {}
        seen: set[str] = set()
        for item, pair in zip(conflicts, pairs, strict=True):
            if pair is not None and item.dedupe_key not in seen:
                seen.add(item.dedupe_key)
                visible[item.id] = pair
        hidden = {item.id for item in conflicts if item.id not in visible}
        if hidden and store is not None:
            await asyncio.to_thread(service.retire_versions, _USER_ID, list(hidden))
        items = [item for item in items if item.id not in hidden]
        unread = result["unread_count"] - sum(item.status == "unread" and item.id in hidden for item in conflicts)
        page = items[offset:offset + limit]
        decisions = [item for item in page if item.id in visible]
        if decisions and profile_conflicts_only and store is not None:
            descriptions = await render_profile_conflict_notifications(
                db_path=store.db_path, pairs=[visible[item.id] for item in decisions],
            )
            for item, (title, body) in zip(decisions, descriptions, strict=True):
                shadow = visible[item.id].shadow
                assert shadow is not None
                item.title, item.body = title, body
                item.payload = {
                    "conflict_type": "profile_conflict",
                    "shadow_id": item.payload["shadow_id"],
                    "authoritative_id": item.payload["authoritative_id"],
                    "private": is_private_trait(shadow["trait_name"]),
                }
        else:
            for item in decisions:
                _hide_conflict_details(item)
        return ListResponse(items=page, unread_count=max(0, unread), total=len(items))

    return list_notifications


def _hide_conflict_details(item: NotificationItemModel) -> None:
    item.title, item.body = profile_conflict_title(), ""
    item.payload = {"conflict_type": "profile_conflict"}


def _notification_item_model(row) -> NotificationItemModel:
    return NotificationItemModel(
        id=row.id,
        kind=row.kind,
        dedupe_key=row.dedupe_key,
        title=row.title,
        body=row.body,
        payload=json.loads(row.payload_json or "{}"),
        status=row.status,
        created_at_ms=row.created_at_ms,
        read_at_ms=row.read_at_ms,
        target=notification_target(row),
    )


def _get_notification_endpoint(service_dep, suppression_dep, memory_dep):
    async def get_notification(
        notification_id: int, x_magi_data_epoch: str = Header(min_length=1, max_length=128),
    ) -> NotificationItemModel:
        if x_magi_data_epoch != os.environ.get("MAGI_DATA_EPOCH"):
            raise HTTPException(status_code=409, detail="Notification data epoch changed")
        row = service_dep()._store.get(notification_id)
        if row is None or row.user_id != _USER_ID or row.status not in {"unread", "read"}:
            raise HTTPException(status_code=404, detail="Notification is no longer available")
        item = _notification_item_model(row)
        if item.payload.get("conflict_type") == "profile_conflict":
            if suppression_dep is not None and await suppression_dep():
                raise HTTPException(status_code=404, detail="Notification is no longer available")
            memory = (memory_dep or _default_unified_memory_dep)()
            current = await current_profile_conflicts(
                memory.l2 if memory else None, [item.payload], entity_id=CANONICAL_SELF_ENTITY_ID,
            )
            if current[0] is None:
                raise HTTPException(status_code=404, detail="Notification is no longer available")
            _hide_conflict_details(item)
        return item

    return get_notification


def _mark_read_endpoint(service_dep: Callable[[], NotificationService]):
    async def mark_read(req: MarkReadRequest) -> dict:
        svc = service_dep()
        if req.all:
            svc.mark_read_all(_USER_ID)
        elif req.ids:
            svc.mark_read(req.ids)
        return {"ok": True}

    return mark_read


def _dismiss_all_endpoint(service_dep: Callable[[], NotificationService]):
    async def dismiss_all() -> dict:
        dismissed = service_dep().dismiss_all(_USER_ID, "explicit")
        return {"ok": True, "dismissed": dismissed}

    return dismiss_all


def _dismiss_endpoint(service_dep: Callable[[], NotificationService]):
    async def dismiss(notification_id: int) -> dict:
        service = service_dep()
        row = service._store.get(notification_id)
        if row is None or row.user_id != _USER_ID:
            raise HTTPException(status_code=404, detail="Notification not found")
        if row.status not in {"unread", "read"}:
            raise HTTPException(status_code=409, detail="Notification is no longer active")
        service.dismiss(notification_id, "explicit")
        return {"ok": True}

    return dismiss


def _action_endpoint(service_dep: Callable[[], NotificationService]):
    async def action(notification_id: int) -> dict:
        service = service_dep()
        row = service._store.get(notification_id)
        if row is None or row.user_id != _USER_ID:
            raise HTTPException(status_code=404, detail="Notification not found")
        if row.dedupe_key.startswith("profile_conflict:"):
            raise HTTPException(status_code=409, detail="Profile conflicts require a decision")
        service.action(notification_id)
        return {"ok": True}

    return action


def _resolve_conflict_endpoint(
    service_dep: Callable[[], NotificationService],
    unified_memory_dep: Callable[[], UnifiedMemoryStore | None] | None,
    suppression_dep: Callable[[], Awaitable[bool]] | None,
):
    async def resolve_conflict(
        notification_id: int,
        body: ResolveConflictRequest,
    ) -> ResolveConflictResponse:
        if suppression_dep is not None and await suppression_dep():
            raise HTTPException(status_code=409, detail="Memory changes are pending")
        return await _resolve_profile_conflict_notification(
            notification_id=notification_id,
            body=body,
            service_dep=service_dep,
            unified_memory_dep=unified_memory_dep,
        )

    return resolve_conflict


async def _resolve_profile_conflict_notification(
    *,
    notification_id: int,
    body: ResolveConflictRequest,
    service_dep: Callable[[], NotificationService],
    unified_memory_dep: Callable[[], UnifiedMemoryStore | None] | None,
) -> ResolveConflictResponse:
    svc = service_dep()
    row = svc._store.get(notification_id)
    if row is None or row.user_id != _USER_ID:
        raise HTTPException(status_code=404, detail="Notification not found")
    payload = json.loads(row.payload_json)
    version = notification_conflict_version(payload)
    if version is None:
        raise HTTPException(status_code=400, detail="Not a versioned profile conflict")
    restoring = body.action == "restore"
    if row.status not in ({"dismissed"} if restoring else {"read", "unread"}):
        raise HTTPException(status_code=409, detail="The profile conflict has changed")
    memory = _resolve_unified_memory(unified_memory_dep)
    pairs = await current_profile_conflicts(memory.l2, [payload], entity_id=CANONICAL_SELF_ENTITY_ID)
    if pairs[0] is None:
        raise HTTPException(status_code=409, detail="The profile conflict has changed")
    if restoring:
        if not svc.restore(_USER_ID, notification_id):
            raise HTTPException(status_code=409, detail="The profile conflict has changed")
        return ResolveConflictResponse(status="restored", action=body.action, resolved=False)
    try:
        result = await memory.l2.resolve_shadow_conflict(
            shadow_id=version.shadow_id,
            action=body.action,
            expected_authoritative_id=version.authoritative_id,
            expected_shadow_updated_at=version.shadow_updated_at,
            expected_authoritative_updated_at=version.authoritative_updated_at,
        )
    except MemoryCorrectionConflictError as exc:
        raise HTTPException(status_code=409, detail="The profile conflict has changed") from exc
    if result is None:
        raise HTTPException(status_code=409, detail="The profile conflict has changed")
    svc.action(notification_id)
    return ResolveConflictResponse(status="resolved", action=body.action, resolved=True)


def _resolve_unified_memory(unified_memory_dep: Callable[[], UnifiedMemoryStore | None] | None):
    get_unified_memory = (
        unified_memory_dep if unified_memory_dep is not None else _default_unified_memory_dep
    )
    unified_memory = get_unified_memory()
    if unified_memory is None or unified_memory.l2 is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Memory system not available",
        )
    return unified_memory


def _default_service() -> NotificationService:
    from magi.notifications.store import get_notification_store
    from magi.system_suggestions.dismissals import record_dismissal

    return NotificationService(store=get_notification_store(), record_dismissal=record_dismissal)


def _default_unified_memory_dep() -> UnifiedMemoryStore | None:
    try:
        from magi.memory.provider import get_unified_memory

        return get_unified_memory()
    except RuntimeError:
        return None


async def _default_profile_conflict_suppression_dep() -> bool:
    from magi.api.runtime_dependencies import require_chat_read_service

    try:
        pending_count = (
            await require_chat_read_service().aget_interrupted_global_clear_count()
        )
    except RuntimeError:
        pending_count = None
    from magi.config import get_config

    return pending_count is not None or not get_config().agent.memory.l2.shadow_conflict_notification_enabled


def _build_production_notifications_router() -> APIRouter:
    return build_default_notifications_router(
        service_dep=_default_service,
        unified_memory_dep=_default_unified_memory_dep,
        profile_conflict_suppression_dep=_default_profile_conflict_suppression_dep,
    )


notifications_router: APIRouter = _build_production_notifications_router()

__all__ = ["build_default_notifications_router", "notifications_router"]
