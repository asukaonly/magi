"""Tests for POST /notifications/{notification_id}/resolve-conflict (PB-T3).

Verifies:
- confirm action promotes shadow + marks notification actioned (200, resolved=True)
- reject action discards shadow + marks notification actioned (200, resolved=True)
- stale or already resolved decisions → 409
- non-conflict notification → 400
- unknown notification id → 404
- l2 store unavailable → 503
"""

from __future__ import annotations

import json
import sqlite3

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.notifications.service import NotificationService
from magi.notifications.store import NotificationRow, NotificationStore
from magi.api.routers.notifications_routes import build_default_notifications_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router

from _shared.memory_schema import apply_memory_shared_schema


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

_ENTITY_ID = "user:local_user"
_TRAIT_NAME = "diet_preference"
_TARGET_ID = "topic:vegan"

_CANDIDATE_BASE = {
    "entity_id": _ENTITY_ID,
    "entity_type": "user",
    "trait_family": "preference_profile",
    "trait_name": _TRAIT_NAME,
    "trait_value": "vegan",
    "confidence_score": 0.40,
    "evidence_events": ["evt-api-test-1"],
    "volatility_index": 0.2,
    "source_domain": "user_authored",
    "inference_depth": "topology_only",
    "validation_state": "tentative",
    "first_inferred_at": 1_710_000_000.0,
    "last_validated_at": 1_710_000_000.0,
    "target_entity_id": _TARGET_ID,
    "target_entity_type": "topic",
    "target_scope": "entity_bound",
    "temporal_scope": "stable",
    "decay_policy": "evidence_only",
    "decay_anchor_at": 1_710_000_000.0,
    "context_ref_id": "",
    "expires_at": None,
    "memory_subdomain": "",
    "natural_summary": "",
}


@pytest_asyncio.fixture
async def l2_store(tmp_path):
    from magi.memory.l2.store import L2CognitionStore

    db_path = str(tmp_path / "l2.db")
    await apply_memory_shared_schema(db_path)
    store = L2CognitionStore(db_path=db_path)
    await store.initialize()
    return store


class _FakeUnifiedMemory:
    def __init__(self, l2_store):
        self.l2 = l2_store


@pytest_asyncio.fixture
async def setup(tmp_path, l2_store):
    """Return (TestClient, notif_store, l2_store) with a seeded shadow conflict."""
    # Build notification store.
    ns = NotificationStore(str(tmp_path / "notifications.db"))
    ns.ensure_schema()
    svc = NotificationService(store=ns)

    unified_memory = _FakeUnifiedMemory(l2_store)

    # Create shadow: authoritative "vegan" (user_authored) + inferred "omnivore" → shadow.
    auth_id = await l2_store.upsert_assertion_candidate({
        **_CANDIDATE_BASE,
        "trait_value": "vegan",
        "source_domain": "user_authored",
        "evidence_events": ["evt-auth-resolve-1"],
    })
    shadow_id = await l2_store.upsert_assertion_candidate({
        **_CANDIDATE_BASE,
        "trait_value": "omnivore",
        "source_domain": "external_activity",
        "evidence_events": ["evt-inf-resolve-1"],
        "first_inferred_at": 1_710_000_100.0,
        "last_validated_at": 1_710_000_100.0,
    })

    app = FastAPI()
    router = build_default_notifications_router(service_dep=lambda: svc, unified_memory_dep=lambda: unified_memory)
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["notifications"]))
    client = TestClient(app)
    page = client.get("/notifications?profile_conflicts_only=true").json()
    assert page["total"] == 1
    notif_id = page["items"][0]["id"]
    return client, ns, l2_store, notif_id, shadow_id, auth_id


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resolve_conflict_confirm(setup):
    """confirm promotes the shadow and marks the notification actioned."""
    client, ns, l2_store, notif_id, shadow_id, auth_id = setup

    r = client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "resolved"
    assert body["action"] == "confirm"
    assert body["resolved"] is True

    # Notification marked actioned (no longer in the default visible feed).
    row = ns.get(notif_id)
    assert row is not None
    assert row.status == "actioned"

    # Shadow is now promoted to stable.
    promoted = await l2_store.get_tom_assertion(assertion_id=shadow_id)
    assert promoted is not None
    assert promoted["status"] == "stable"
    assert promoted["user_feedback"] == "confirmed"


@pytest.mark.asyncio
async def test_resolve_conflict_reject(setup):
    """reject discards the shadow and marks the notification actioned."""
    client, ns, l2_store, notif_id, shadow_id, auth_id = setup

    r = client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "reject"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "resolved"
    assert body["action"] == "reject"
    assert body["resolved"] is True

    # Notification marked actioned.
    row = ns.get(notif_id)
    assert row is not None
    assert row.status == "actioned"

    # Shadow is now user_rejected.
    rejected = await l2_store.get_tom_assertion(assertion_id=shadow_id)
    assert rejected is not None
    assert rejected["validation_state"] == "user_rejected"


@pytest.mark.asyncio
async def test_chat_resolution_retires_notification_and_rejects_old_action(setup):
    client, ns, l2_store, notif_id, shadow_id, auth_id = setup
    await l2_store.resolve_shadow_conflict(shadow_id=shadow_id, action="reject")
    assert client.get("/notifications").json() == {"total": 0, "items": [], "unread_count": 0}
    assert client.get("/notifications?profile_conflicts_only=true").json()["total"] == 0
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"}).status_code == 409
    assert (await l2_store.get_tom_assertion(assertion_id=auth_id))["trait_value"] == "vegan"


@pytest.mark.asyncio
async def test_defer_restore_and_replace_versions(setup):
    client, ns, l2_store, notif_id, shadow_id, auth_id = setup
    bell = client.get("/notifications").json()["items"][0]
    assert bell["body"] == ""
    assert bell["payload"] == {"conflict_type": "profile_conflict"}
    assert "omnivore" not in ns.get(notif_id).payload_json
    assert client.post(f"/notifications/{notif_id}/dismiss").status_code == 200
    ns.delete_expired_user_notifications(10**15)
    assert client.get("/notifications?profile_conflicts_only=true").json()["total"] == 0
    deferred = client.get("/notifications?profile_conflicts_only=true&deferred=true").json()
    assert deferred["total"] == 1 and deferred["items"][0]["id"] == notif_id
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"}).status_code == 409
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "restore"}).status_code == 200
    assert client.get("/notifications?profile_conflicts_only=true").json()["total"] == 1
    assert ns.get(notif_id).status == "read"
    assert (await l2_store.get_tom_assertion(assertion_id=shadow_id))["status"] == "shadow"
    with sqlite3.connect(l2_store.db_path) as db:
        db.execute("UPDATE tom_trait_assertions SET updated_at=updated_at+1 WHERE assertion_id=?", (auth_id,))
    page = client.get("/notifications?profile_conflicts_only=true").json()
    assert page["total"] == 1
    assert page["items"][0]["id"] != notif_id
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "reject"}).status_code == 409
    assert (await l2_store.get_tom_assertion(assertion_id=shadow_id))["status"] == "shadow"


@pytest.mark.asyncio
@pytest.mark.parametrize("deferred", [False, True])
async def test_evidence_refresh_does_not_repeat_a_decision(setup, deferred):
    client, ns, store, notif_id, shadow_id, _ = setup
    if deferred:
        assert client.post(f"/notifications/{notif_id}/dismiss").status_code == 200
    else:
        assert client.post("/notifications/mark-read", json={"ids": [notif_id]}).status_code == 200
    new_id = await store.upsert_assertion_candidate({
        **_CANDIDATE_BASE,
        "trait_value": "omnivore",
        "source_domain": "external_activity",
        "evidence_events": ["extra-evidence"],
        "last_validated_at": 1_710_000_200.0,
    })
    assert new_id == shadow_id
    page = client.get("/notifications", params={"profile_conflicts_only": True, "deferred": deferred}).json()
    assert page["total"] == 1
    assert page["unread_count"] == 0
    item = page["items"][0]
    assert item["id"] != notif_id
    assert item["status"] == ("dismissed" if deferred else "read")
    assert item["created_at_ms"] == ns.get(notif_id).created_at_ms
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"}).status_code == 409
    assert client.get("/notifications").json()["total"] == int(not deferred)


@pytest.mark.asyncio
async def test_new_candidate_in_same_slot_invalidates_old_notification(setup):
    client, ns, l2_store, notif_id, shadow_id, auth_id = setup
    new_id = await l2_store.upsert_assertion_candidate({
        **_CANDIDATE_BASE,
        "trait_value": "vegetarian",
        "source_domain": "external_activity",
        "evidence_events": ["evt-inf-resolve-2"],
        "first_inferred_at": 1_710_000_200.0,
        "last_validated_at": 1_710_000_200.0,
    })
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"}).status_code == 409
    page = client.get("/notifications?profile_conflicts_only=true").json()
    assert page["total"] == 1
    item = page["items"][0]
    assert item["id"] != notif_id
    assert item["payload"]["shadow_id"] == new_id
    assert json.loads(ns.get(item["id"]).payload_json)["shadow_id"] == new_id
    assert client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"}).status_code == 409
    assert (await l2_store.get_tom_assertion(assertion_id=auth_id))["trait_value"] == "vegan"


@pytest.mark.asyncio
async def test_import_of_older_evidence_preserves_the_latest_decision(setup):
    client, _, store, notif_id, shadow_id, _ = setup
    older = await store.upsert_assertion_candidate({
        **_CANDIDATE_BASE,
        "trait_value": "vegetarian",
        "source_domain": "external_activity",
        "evidence_events": ["earlier-import"],
        "first_inferred_at": 1_710_000_050.0,
        "last_validated_at": 1_710_000_050.0,
    })
    assert older != shadow_id
    page = client.get("/notifications?profile_conflicts_only=true").json()
    assert page["total"] == 1
    assert page["items"][0]["id"] == notif_id
    assert page["items"][0]["payload"]["shadow_id"] == shadow_id
    response = client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"})
    assert response.status_code == 200
    assert (await store.get_tom_assertion(assertion_id=shadow_id))["user_feedback"] == "confirmed"


def test_resolve_conflict_non_conflict_notification(tmp_path):
    """A plain suggestion notification → 400."""
    ns = NotificationStore(str(tmp_path / "notifications.db"))
    ns.ensure_schema()
    svc = NotificationService(store=ns)

    notif_id = ns.insert(NotificationRow(
        user_id="local_user",
        kind="suggestion",
        dedupe_key="browser_history",
        title="Use browser history",
        body="Install the browser extension.",
        payload_json='{"category": "browser_history"}',
        status="unread",
        created_at_ms=1_710_000_000_000,
    ))

    app = FastAPI()
    app.include_router(
        build_default_notifications_router(
            service_dep=lambda: svc,
            unified_memory_dep=lambda: _FakeUnifiedMemory(None),
        )
    )
    client = TestClient(app)
    r = client.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"})
    assert r.status_code == 400, r.text


def test_resolve_conflict_unknown_notification_id(tmp_path):
    """Unknown notification id → 404."""
    ns = NotificationStore(str(tmp_path / "notifications.db"))
    ns.ensure_schema()
    svc = NotificationService(store=ns)

    app = FastAPI()
    app.include_router(
        build_default_notifications_router(
            service_dep=lambda: svc,
            unified_memory_dep=lambda: _FakeUnifiedMemory(None),
        )
    )
    client = TestClient(app)
    r = client.post("/notifications/99999/resolve-conflict", json={"action": "reject"})
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_resolve_conflict_l2_unavailable(setup):
    """When unified_memory is None → 503."""
    client_orig, ns, l2_store, notif_id, shadow_id, auth_id = setup

    # Build a client with no unified_memory.
    svc = NotificationService(store=ns)
    app2 = FastAPI()
    app2.include_router(
        build_default_notifications_router(
            service_dep=lambda: svc,
            unified_memory_dep=lambda: None,
        )
    )
    client2 = TestClient(app2, raise_server_exceptions=False)
    r = client2.post(f"/notifications/{notif_id}/resolve-conflict", json={"action": "confirm"})
    assert r.status_code == 503, r.text
