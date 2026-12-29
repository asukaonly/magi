"""A reversible seal must suppress every personal-history projection of the source."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from _shared.album import CHAT, MESSAGE, REFLECTION, album as album, note_services as note_services
from _shared.memory_model_transport import summary_transport
from magi.core.sqlite import sqlite_connection_async
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.history_governance import governance_revision
from magi.memory.manual_entries.application import update_manual_entry
from magi.memory.manual_entries.commands import ManualEntryUpdateBody
from magi.memory.personal_history import PersonalHistory
from magi.memory.shared_clear import clear_shared_structured_memory
from magi.timeline.service import TimelineService
from memory.test_durable_forgetting import _event


async def _seal(client, key="first"):
    result = await client.post("seals", json={"event_id": key})
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    return result.json()


async def test_paired_chat_seal_requires_the_current_handle_even_after_resealing(album):
    client, memory = album
    await memory.l1.store(
        replace(
            _event("answer", author_type="assistant", turn_id="turn-first", message_id="answer-id"),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.post("keeps", json=dict(MESSAGE, keep=True))).status_code == 200
    status = await client.post("seals/chat/read", json=MESSAGE)
    assert status.headers["cache-control"] == "no-store" and status.json() == {"seal_id": None}
    command = dict(MESSAGE, seal=True, seal_id=None)
    sealed = await client.post("seals/chat", json=command)
    assert sealed.status_code == 200 and sealed.headers["cache-control"] == "no-store"
    key = sealed.json()
    assert set(key) == {"seal_id"} and len(key["seal_id"]) == 32
    assert (await client.post("seals/chat/read", json=MESSAGE)).json() == key
    assert (await client.post("seals/chat", json=command)).json() == key
    assert (await client.post("keeps/read", json=MESSAGE)).status_code == 404
    for original in ("first", "answer"):
        assert (await client.get(f"events/{original}/around")).status_code == 404
    assert (await client.post("seals/release", json=key)).status_code == 200
    current = await _seal(client, "answer")
    assert current != key
    assert (
        await client.post("seals/chat", json=dict(MESSAGE, seal=False, **key))
    ).status_code == 409
    assert (await client.post("seals/chat/read", json=MESSAGE)).json() == current
    assert (await client.post("seals/chat", json=dict(MESSAGE, seal=False, **current))).json() == {
        "seal_id": None
    }
    assert (await client.post("keeps/read", json=MESSAGE)).json() == {"kept": True}
    assert (await client.get("events/answer/around")).status_code == 200


async def test_chat_seal_never_discloses_another_device_or_unrelated_turn(album, monkeypatch):
    client, memory = album
    await memory.l1.store(
        replace(
            _event("answer", author_type="assistant", turn_id="turn-first", message_id="answer-id"),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    protected = await _seal(client, "private")
    client.headers["x-magi-client-id"] = "paired"
    monkeypatch.setenv("MAGI_DATA_EPOCH", "new")
    client.headers["x-magi-data-epoch"] = "stale"
    seal = dict(seal=True, seal_id=None)
    for path, body in (("seals/chat", seal), ("seals/chat/read", {})):
        assert (await client.post(path, json=dict(MESSAGE, **body))).status_code == 409
    client.headers["x-magi-data-epoch"] = "new"
    for update in (
        {"message_id": "message-private"},
        {"session_id": "bad"},
        {"message_id": "answer-id"},
    ):
        target = dict(MESSAGE, **update)
        assert (await client.post("seals/chat/read", json=target)).status_code == 404
        assert (await client.post("seals/chat", json=dict(target, **seal))).status_code == 404
    for invalid in (
        {"seal": False, "seal_id": None},
        {"seal": True, **protected},
        {"seal": "true", "seal_id": None},
        {"seal": False, "seal_id": "bad"},
        {"seal": True},
        {**seal, "turn_id": "other"},
    ):
        assert (await client.post("seals/chat", json=dict(MESSAGE, **invalid))).status_code == 422
    assert (
        await client.post("seals/chat", json=dict(MESSAGE, seal=False, **protected))
    ).status_code == 409
    client.headers.clear()
    assert (await client.post("seals/chat/read", json=MESSAGE)).status_code == 403
    client.headers["x-magi-client-id"] = "local-owner"
    assert (
        await client.post("seals/chat/read", json=dict(MESSAGE, message_id="message-private"))
    ).json() == protected


async def test_selections_are_atomic_and_share_one_restore_handle_per_turn(album):
    client, memory = album
    await memory.l1.store(
        replace(
            _event("answer", author_type="assistant", turn_id="turn-first", content="same turn"),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    client.headers["x-magi-client-id"] = "paired"
    for keys in (["first", "absent"], ["first", "private"]):
        assert (await client.post("seals", json={"event_ids": keys})).status_code == 404
        assert not (await client.post("seals/list", json={})).json()["items"]
    for keys in ([], ["first"], ["first", "first"], ["first", " "], [str(i) for i in range(51)]):
        assert (await client.post("seals", json={"event_ids": keys})).status_code == 422
    keys = ["answer", "second", "first"]
    receipt = await client.post("seals", json={"event_ids": keys})
    assert receipt.json() == {"selected": 3, "sealed": 2}
    assert not (await client.post("album", json=CHAT)).json()["items"]
    shelf = (await client.post("seals/list", json={})).json()
    assert len(shelf["items"]) == 2
    for item in shelf["items"]:
        handle = {"seal_id": item["seal_id"]}
        assert (await client.post("seals/open", json=handle)).json()["content"] != "same turn"
        assert (await client.post("seals/release", json=handle)).status_code == 200
    for key in keys:
        assert (await client.get(f"events/{key}/around")).status_code == 200


async def test_seal_suppresses_a_turn_but_preserves_the_underlying_original_and_keep(album):
    client, memory = album
    await memory.l1.store(
        replace(
            _event(
                "echo",
                author_type="assistant",
                turn_id="turn-first",
                content="reply quoting coffee",
            ),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    assert (await client.post("keeps", json=dict(MESSAGE, keep=True))).status_code == 200
    cursor = (await client.post("find", json={"limit": 1})).json()["next_cursor"]
    revision = await governance_revision(memory)
    handle = await _seal(client)
    assert await _seal(client) == handle
    assert (await client.post("find", json={"limit": 1, "cursor": cursor})).status_code == 409
    assert (await client.post("keeps/read", json=MESSAGE)).status_code == 404
    assert not (await client.post("find", json={"query": "coffee"})).json()["events"]
    for key in ("first", "echo"):
        assert (await client.get(f"events/{key}/around")).status_code == 404
    assert (await client.get("events/second/around")).status_code == 200
    assert "coffee" not in (await client.post("album", json=CHAT)).text
    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    assert not await history.derivatives([{"source_event_ids": ["first", "second"]}])
    assert (await memory.l1.fetch_events(["first"]))[0]["content"] == "a cup of coffee"
    items = (await client.post("seals/list", json={})).json()
    assert items == {
        "next_cursor": None,
        "items": [{**handle, "source": "chat", "timestamp": 1720000000.0}],
    }
    opened = await client.post("seals/open", json=handle)
    assert opened.json()["content"] == "a cup of coffee"
    assert (await client.get("events/first/around")).status_code == 404
    assert (await client.post("seals/release", json=handle)).json() == {"ok": True}
    assert (await client.post("seals/open", json=handle)).status_code == 404
    assert (await client.post("keeps/read", json=MESSAGE)).json()["kept"]
    assert "coffee" in (await client.post("album", json=CHAT)).text
    assert (await client.get("events/echo/around")).status_code == 200
    assert revision != await governance_revision(memory)


async def test_seal_rechecks_device_withdrawal_and_clear(album):
    client, memory = album
    handle = await _seal(client, "private")
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.post("seals/list", json={})).json() == {"items": [], "next_cursor": None}
    for path in ("open", "release"):
        assert (await client.post("seals/" + path, json=handle)).status_code == 404
    assert (await client.post("seals", json={"event_id": "private"})).status_code == 404
    for command in ({"event_id": " "}, {"event_id": "first", "owner_id": "owner"}):
        assert (await client.post("seals", json=command)).status_code == 422
    assert (await client.post("seals/open", json={"event_id": "private"})).status_code == 422
    client.headers.clear()
    assert (await client.post("seals/list", json={})).status_code == 403
    client.headers["x-magi-client-id"] = "local-owner"
    async with sqlite_connection_async(memory.memory_db_path) as db:
        await db.execute("INSERT INTO memory_source_event_tombstones VALUES ('private','forget',1)")
        await db.commit()
    assert (await client.post("seals/open", json=handle)).status_code == 404
    await _seal(client)
    await clear_shared_structured_memory(memory.memory_db_path)
    async with sqlite_connection_async(memory.memory_db_path) as db:
        assert not await db.execute_fetchall("SELECT 1 FROM timeline_seals")


async def test_sealing_manual_entry_withdraws_link_and_day_list_keeping_the_note(
    album, note_services
):
    client, _ = album
    receipt = (await client.post("reflections", json=REFLECTION)).json()
    note = await note_services.store.get(receipt["entry_id"])
    handle = await _seal(client, note.l1_event_id)
    params = {"time_start": note.event_at - 60, "time_end": note.event_at + 60}
    assert not await note_services.store.list_window(**params)
    assert not (await client.post("reflections/read", json={"event_id": "first"})).json()["items"]
    assert (await client.post("seals/open", json=handle)).json()["content"] == note.body
    assert (await client.post("seals/release", json=handle)).status_code == 200
    assert len(await note_services.store.list_window(**params)) == 1
    assert (
        len((await client.post("reflections/read", json={"event_id": "first"})).json()["items"])
        == 1
    )


async def test_seal_invalidates_pending_model_offer_even_after_release(album):
    client, memory = album
    async with summary_transport() as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(CHAT, intent="prepare"))).json()["offer"]
        handle = await _seal(client)
        assert (await client.post("seals/release", json=handle)).status_code == 200
        result = await client.post("album", json=dict(CHAT, intent="select", token=offer["token"]))
        assert result.status_code == 409 and not bodies


async def test_edit_of_sealed_note_keeps_replacement_hidden(album, note_services):
    client, _ = album
    receipt = (await client.post("reflections", json=REFLECTION)).json()
    note = await note_services.store.get(receipt["entry_id"])
    handle = await _seal(client, note.l1_event_id)
    await update_manual_entry(
        note.entry_id,
        ManualEntryUpdateBody(body="Remembered the other cup", expected_revision=note.revision),
        services=note_services,
    )
    updated = await note_services.store.get(note.entry_id)
    assert updated.l1_event_id != note.l1_event_id
    assert (await client.get(f"events/{updated.l1_event_id}/around")).status_code == 404
    assert (await client.post("seals/open", json=handle)).json()["content"] == updated.body
    assert (await client.post("seals/release", json=handle)).status_code == 200
    assert (await client.get(f"events/{updated.l1_event_id}/around")).status_code == 200
    assert (await client.get(f"events/{note.l1_event_id}/around")).status_code == 404


@pytest.mark.parametrize("scale", ["day", "hour", "week", "month"])
async def test_sealed_original_is_absent_from_calendar_and_direct_context(
    album, monkeypatch, scale
):
    client, memory = album
    service = TimelineService(memory)
    monkeypatch.setattr("magi.api.routers.timeline.get_timeline_service", lambda: service)
    assert (await client.get("context/first")).status_code == 200
    await _seal(client)
    assert (await client.get("context/first")).status_code == 404
    assert (
        "coffee" not in (await client.post("context", json={"event_ids": ["first", "second"]})).text
    )
    result = await client.get(
        "viewport",
        params={
            "scale": scale,
            "start": 1719964800,
            "end": 1720051200,
            "timezone": "UTC",
        },
    )
    assert result.status_code == 200, result.text
    assert "coffee" not in result.text and "there was a cat" in result.text


async def test_concurrent_seal_blocks_late_viewport_response(album, monkeypatch):
    client, _ = album

    async def during_read(**kwargs):
        await _seal(client)
        return {"secret": "prior selection"}

    monkeypatch.setattr(
        "magi.api.routers.timeline.get_timeline_service",
        lambda: SimpleNamespace(get_viewport=during_read),
    )
    result = await client.get("viewport", params={"scale": "day", "start": 0, "end": 6000})
    assert result.status_code == 409 and "secret" not in result.text
