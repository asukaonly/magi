"""Closed-month reads are stable references. Scope changes must not reveal a cached excerpt."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace

import pytest

from _shared.album import MONTH, album as album
from _shared.album_sources import ZONE, instant
from _shared.memory_model_transport import summary_transport
from magi.core.sqlite import sqlite_connection_async, sqlite_transaction_async
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.memory.personal_history import PersonalHistory
from magi.memory.seal_store import SealStore
from memory.test_durable_forgetting import _event

REVIEW = "album/review"
EDITION = "album/edition"
READ = dict(MONTH, intent="read", read=["chat"])
STATUS = dict(MONTH, intent="status")


async def _read(client):
    response = await client.post(REVIEW, json=READ)
    assert response.status_code == 200 and response.json()["receipt"]
    return response.json()


def _save(reading, previous=None):
    return dict(MONTH, intent="save", receipt=reading["receipt"], previous=previous)


def _open(edition):
    return dict(
        MONTH, intent="open", read=edition["read"], share=edition["share"], token=edition["version"]
    )


async def _model_edition(client, memory):
    async with summary_transport(replies=['{"passages":[[2]]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        scope = dict(READ, share=["chat"], intent="prepare")
        view = (await client.post(REVIEW, json=scope)).json()
        assert not view["receipt"]
        selection = dict(scope, intent="select", token=view["offer"]["token"])
        result = (await client.post(REVIEW, json=selection)).json()
        assert len(bodies) == 1 and result["passages"][0][0]["event_id"] == "second"
        assert (
            await client.post(EDITION, json=_save({"receipt": selection["token"]}))
        ).status_code == 409
        saved = await client.post(EDITION, json=_save(result))
        assert saved.status_code == 200, saved.text
        return saved.json()["edition"], result["passages"]


async def test_resume_rechecks_all_model_inputs_and_never_sends_again(album):
    client, memory = album
    async with summary_transport(replies=['{"passages":[[2],[1]]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        scope = dict(READ, share=["chat"], intent="prepare")
        offer = (await client.post(REVIEW, json=scope)).json()["offer"]
        selection = dict(scope, intent="select", token=offer["token"])
        result = (await client.post(REVIEW, json=selection)).json()
        back = dict(scope, intent="resume", token=result["receipt"])
        for change in ({"share": []}, {"read": ["notes", "chat"]}, {"token": offer["token"]}):
            assert (await client.post(REVIEW, json={**back, **change})).status_code == 409
        client.headers["x-magi-client-id"] = "another-device"
        assert (await client.post(REVIEW, json=back)).status_code == 409
        client.headers["x-magi-client-id"] = "local-owner"
        response = await client.post(REVIEW, json=back)
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == result
        assert (await client.post(EDITION, json=_save(result))).status_code == 200
        assert (await client.post(REVIEW, json=back)).status_code == 409
        assert len(bodies) == 1


async def test_unsaved_resume_expires_and_does_not_follow_changed_references(album, monkeypatch):
    from magi.timeline.album import editions

    client, memory = album
    local = await _read(client)
    back = dict(READ, intent="resume", token=local["receipt"])
    assert (await client.post(REVIEW, json=back)).json() == local
    grant = editions._RECEIPTS[local["receipt"]]
    monkeypatch.setitem(editions._RECEIPTS, local["receipt"], replace(grant, expires=0))
    assert (await client.post(REVIEW, json=back)).status_code == 409
    back["token"] = (await _read(client))["receipt"]
    store = OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER)
    await store.respond("less", ["first"], None)
    await store.respond("undo", ["first"], "less")
    assert (await client.post(REVIEW, json=back)).status_code == 409


async def test_rolling_reading_can_resume_but_cannot_create_a_saved_edition(album):
    client, memory = album
    now = datetime.now(ZONE)
    await memory.l1.store(
        replace(
            _event(
                "current",
                timestamp=now.timestamp() - 120,
                turn_id="new",
                message_id="current",
                content="The old tree outside my window has new leaves",
            ),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    moving = dict(
        intent="read",
        read=["chat"],
        recent_through=now.date().isoformat(),
        timezone=MONTH["timezone"],
    )
    reading = (await client.post(REVIEW, json=moving)).json()
    assert reading["receipt"] and reading["passages"]
    resume = dict(moving, intent="resume", token=reading["receipt"])
    assert (await client.post(REVIEW, json=resume)).json() == reading
    assert (await client.post(EDITION, json=_save(reading))).status_code == 409


async def test_reopen_after_later_arrivals_preserves_model_order_without_calling_it(album):
    client, memory = album
    edition, original = await _model_edition(client, memory)
    memory.scenario_llm_pool = SimpleNamespace(get=lambda *_: pytest.fail("unexpected model call"))
    async with sqlite_connection_async(memory.memory_db_path, profile="readonly") as db:
        all_fields = await db.execute_fetchall("SELECT * FROM timeline_album_editions")
        links = await db.execute_fetchall(
            "SELECT event_id FROM timeline_album_inputs ORDER BY event_id"
        )
        assert [row[0] for row in links] == ["first", "second"]
        assert len(all_fields) == 1
        fields = str(tuple(all_fields[0]))
        assert all(
            value not in fields
            for value in ("there was a cat", "coffee", "local-owner", "fixture-model", "second")
        )
    await memory.l1.store(
        replace(
            _event(
                "unrelated",
                timestamp=instant(1),
                turn_id="new-turn",
                message_id="new-message",
                content="The ferry crossed the bay",
            ),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    status = await client.post(EDITION, json=STATUS)
    assert status.json()["edition"] == edition and status.headers["cache-control"] == "no-store"
    assert "there was a cat" not in status.text
    view = await client.post(REVIEW, json=_open(edition))
    assert view.status_code == 200, view.text
    assert view.json()["passages"] == original and view.json()["receipt"] is None
    for change in (
        {"read": ["notes", "chat"]},
        {"share": []},
        {"month": "2024-08"},
        {"timezone": "UTC"},
    ):
        result = await client.post(REVIEW, json={**_open(edition), **change})
        assert result.status_code == 409 and "there was a cat" not in result.text
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.post(EDITION, json=STATUS)).json()["edition"] is None
    assert (await client.post(REVIEW, json=_open(edition))).status_code == 409


@pytest.mark.parametrize("change", ["less", "seal", "forget", "corrupt"])
async def test_withdrawal_of_an_unselected_original_never_exposes_saved_passages(album, change):
    client, memory = album
    edition, _ = await _model_edition(client, memory)
    if change == "less":
        store = OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER)
        await store.respond("less", ["first"], None)
        await store.respond("undo", ["first"], "less")
    if change == "seal":
        seals = SealStore(
            PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        )
        await seals.release(await seals.seal("first"))
    if change == "forget":
        async with sqlite_transaction_async(memory.memory_db_path) as db:
            await db.execute(
                "INSERT INTO memory_source_event_tombstones VALUES ('first','forget',1)"
            )
    if change == "corrupt":
        async with sqlite_transaction_async(memory.memory_db_path) as db:
            await db.execute("UPDATE timeline_album_editions SET passages='[[1]]'")
    else:
        assert (await client.post(EDITION, json=STATUS)).json()["edition"] is None
    result = await client.post(REVIEW, json=_open(edition))
    assert result.status_code == 409 and "there was a cat" not in result.text
    assert "a cup of coffee" not in result.text


async def test_replace_and_remove_require_the_exact_edition_and_do_not_delete_originals(album):
    client, _ = album
    first = await _read(client)
    save = _save(first)
    version = (await client.post(EDITION, json=save)).json()["edition"]
    assert version["share"] == [] and version["read"] == ["chat"]
    assert (await client.post(EDITION, json=save)).status_code == 409
    assert (await client.post(EDITION, json=_save(await _read(client)))).status_code == 409
    assert (await client.post(REVIEW, json=_open(version))).json()["passages"] == first["passages"]
    replacement = _save(await _read(client), version["version"])
    current = (await client.post(EDITION, json=replacement)).json()["edition"]
    assert version != current
    remove = dict(MONTH, intent="remove", previous=version["version"])
    assert (await client.post(EDITION, json=remove)).status_code == 409
    assert (await client.post(REVIEW, json=_open(version))).status_code == 409
    remove["previous"] = current["version"]
    assert (await client.post(EDITION, json=remove)).json()["edition"] is None
    assert (await _read(client))["passages"] == first["passages"]


async def test_invalid_save_grants_and_moving_windows_are_rejected(album):
    client, memory = album
    now = datetime.now(ZONE)
    moving = dict(
        intent="read",
        read=["chat"],
        recent_through=now.date().isoformat(),
        timezone=MONTH["timezone"],
    )
    assert (await client.post(REVIEW, json=moving)).json()["receipt"] is None
    for body in (
        dict(STATUS, month=now.strftime("%Y-%m")),
        dict(moving, intent="status"),
        dict(STATUS, intent="save"),
        dict(STATUS, intent="remove"),
        dict(STATUS, intent="save", receipt="v" * 43, passages=[[1]]),
        {
            "intent": "status",
            "timezone": MONTH["timezone"],
            "recent_through": now.date().isoformat(),
        },
    ):
        assert (await client.post(EDITION, json=body)).status_code == 422
    invalid = _save(await _read(client))
    invalid["month"] = "2024-08"
    assert (await client.post(EDITION, json=invalid)).status_code == 409
    changed = _save(await _read(client))
    await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
        "less", ["first"], None
    )
    assert (await client.post(EDITION, json=changed)).status_code == 409
    client.headers.clear()
    assert (await client.post(EDITION, json=STATUS)).status_code == 403


async def test_an_undo_cannot_reenable_an_earlier_save_handle(album):
    client, memory = album
    save = _save(await _read(client))
    store = OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER)
    await store.respond("less", ["first"], None)
    await store.respond("undo", ["first"], "less")
    assert (await client.post(EDITION, json=save)).status_code == 409
    assert (await client.post(EDITION, json=STATUS)).json()["edition"] is None
