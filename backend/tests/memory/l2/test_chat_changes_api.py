"""Resolve real L2 writes through the product's filtered public router."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.events.first_context import FIRST_CONTEXT_QUESTIONS
from magi.user_profile.projection_builder import UserProfileProjectionBuilder
from memory.l2.test_chat_changes import prepare
from memory.l2.test_chat_directives import _candidate

_PATH = "/api/memory/l2/chat-changes"
_SOURCE = {"session_id": "session", "message_id": "user-message"}


@pytest.fixture
async def chat_client(l2_store_with_schema, monkeypatch):
    store = l2_store_with_schema
    await prepare(store)
    event = {
        "session_id": "session", "source_item_id": "user-message", "source": "chat", "user_id": "local_user",
        "author_type": "user", "cognition_eligible": True, "event_id": "e", "metadata_json": {},
    }
    memory = SimpleNamespace(
        l1=SimpleNamespace(query_events=AsyncMock(return_value=[event])), l2=store,
        memory_operation_guard=nullcontext, store_governed_l1_event=AsyncMock(return_value="profile-event"),
    )
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    chat = SimpleNamespace(aget_display_message=AsyncMock(return_value=SimpleNamespace(role="user", message_id="user-message")))
    monkeypatch.setattr(dependencies, "get_chat_read_service", lambda: chat)
    app = FastAPI()
    app.include_router(_build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, store, event


async def read(client):
    reply = await client.get(_PATH, params=_SOURCE)
    assert reply.status_code == 200
    return reply.json()["items"]


async def resolve(client, item, action, **kwargs):
    return await client.post(
        f"{_PATH}/{item['change_id']}/resolve",
        json={**_SOURCE, "expected_version": item["version"], "action": action, **kwargs},
    )


@pytest.mark.parametrize("action", ["confirm", "edit", "dismiss"])
async def test_address_action_is_bound_to_source_and_version(chat_client, action):
    client, store, event = chat_client
    await store.upsert_assertion_candidate(_candidate("suggest", "e", "Asuka"))
    item, = await read(client)
    assert (item["kind"], item["value"], item["state"]) == ("address", "Asuka", "proposed")
    for k, v in (("session_id", "other"), ("user_id", "other"), ("source_item_id", "other"),
                 ("author_type", "assistant"), ("deleted_at", 100), ("cognition_eligible", False)):
        before = event.get(k)
        event[k] = v
        assert await read(client) == []
        assert (await resolve(client, item, "confirm")).status_code == 409
        event[k] = before
    assert (await resolve(client, item, "edit", value=" ")).status_code == 422
    args = {"value": "Mika"} if action == "edit" else {}
    response = await resolve(client, item, action, **args)
    assert response.status_code == 200, response.text
    profile = await UserProfileProjectionBuilder(store).build()
    if action == "dismiss":
        assert response.json()["status"] == "empty"
        assert not profile.preferred_form_of_address
        assert (await store.get_tom_assertion(assertion_id=item["assertion_id"]))["status"] == "tentative"
    else:
        applied, = response.json()["items"]
        assert applied["actions"] == ["dismiss"] and applied["state"] == "applied"
        assert profile.preferred_form_of_address == applied["value"] == args.get("value", "Asuka")
    assert (await resolve(client, item, "confirm")).status_code == 409


async def test_manual_name_never_copies_the_original_question(chat_client):
    client, store, event = chat_client
    assert not await read(client)
    event["metadata_json"] = {
        "interaction_kind": "first_context_story",
        "first_context": {"question_id": "preferred_name", "question_text": next(iter(FIRST_CONTEXT_QUESTIONS["preferred_name"]))},
    }
    item, = await read(client)
    assert item["value"] is None and item["actions"] == ["edit", "dismiss"]
    assert (await resolve(client, item, "confirm")).status_code == 409
    result = await resolve(client, item, "edit", value="Aya")
    assert result.status_code == 200
    assert result.json()["items"][0]["value"] == "Aya"


@pytest.mark.parametrize("modify", [False, True])
async def test_shadow_confirm_requires_original_active_pair(chat_client, modify):
    client, store, _ = chat_client
    await store.upsert_assertion_candidate(_candidate("set", "before", "Aya"))
    await store.upsert_assertion_candidate(_candidate("suggest", "e", "Ivy"))
    item, = await read(client)
    assert item["state"] == "proposed"
    if modify:
        await store.upsert_assertion_candidate(_candidate("change", "later", "May"))
    result = await resolve(client, item, "confirm")
    assert result.status_code == (409 if modify else 200)
    profile = await UserProfileProjectionBuilder(store).build()
    assert profile.preferred_form_of_address == ("May" if modify else "Ivy")


async def test_private_receipt_cannot_confirm_blindly_or_leak_content(chat_client):
    client, store, _ = chat_client
    await store.upsert_assertion_candidate(_candidate("remember", "e", "Jane", "identity.real_name"))
    await store.chat_changes.record_requests(["e"], leases=())
    item, = await read(client)
    assert item["value"] is None and item["text"] == "" and item["state"] == "proposed"
    assert item["actions"] == ["dismiss"] and "Jane" not in str(item)
    assert (await resolve(client, item, "confirm")).status_code == 409


async def test_statement_rejected_elsewhere_disappears(chat_client):
    client, store, _ = chat_client
    aid = await store.upsert_assertion_candidate(_candidate(
        "suggest", "e", "Keep it short", "communication.response_style.preferred",
    ))
    item, = await read(client)
    assert item["text"] and item["actions"] == ["confirm", "reject", "dismiss"]
    await store.apply_user_feedback(assertion_id=aid, feedback="rejected")
    assert not await read(client)
    assert (await resolve(client, item, "confirm")).status_code == 409


async def test_host_save_receipt_is_not_duplicated_and_hidden_source_cannot_be_used(chat_client):
    client, store, event = chat_client
    event["metadata_json"] = {"explicit_memory": True}
    event["l1_retrieval_scope"] = "fact_authoritative"
    await store.chat_changes.record_requests(["e"], leases=())
    assert not await read(client)
    event["metadata_json"] = {}
    item, = await read(client)
    assert item["kind"] == "remember"
    dependencies.get_chat_read_service().aget_display_message.return_value = None
    assert not await read(client)
    assert (await resolve(client, item, "dismiss")).status_code == 409


async def test_rename_with_a_prohibition_shows_only_the_new_address(chat_client):
    client, store, _ = chat_client
    await store.upsert_assertion_candidate(_candidate("set", "e", "May"))
    await store.upsert_assertion_candidate(_candidate("stop", "e", "Aya", "communication.address.disallowed"))
    item, = await read(client)
    assert item["value"] == "May" and item["kind"] == "address"
    assert (await resolve(client, item, "dismiss")).json()["status"] == "empty"
