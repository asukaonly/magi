"""A forgotten message must never release another member of its sealed chat turn."""

from dataclasses import replace

import pytest

from _shared.album import MESSAGE, album as album
from magi.core.sqlite import sqlite_connection_async
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.seal_members import repair_sealed_turns
from magi.memory.sealed_originals import snapshot
from magi.memory.source_read_governance import SourceReadGovernance
from memory.test_durable_forgetting import _event


def _reply(session="session-1", key="answer"):
    return replace(
        _event(
            key,
            session_id=session,
            author_type="assistant",
            content="reply quoting the owner",
            turn_id="turn-first",
            message_id=key + "-id",
        ),
        user_id=CANONICAL_LOCAL_USER,
    )


async def _forget(memory, event_id):
    async with sqlite_connection_async(memory.memory_db_path) as db:
        await db.execute(
            "INSERT INTO memory_source_event_tombstones VALUES (?, 'forget', 1)", (event_id,)
        )
        await db.commit()


@pytest.mark.parametrize(
    ("anchor", "survivor", "content"),
    [("first", "answer", "reply quoting the owner"), ("answer", "first", "a cup of coffee")],
)
async def test_forgetting_one_message_does_not_restore_a_sealed_turn(
    album, anchor, survivor, content
):
    client, memory = album
    await memory.l1.store(_reply())
    await memory.l1.store(_reply("other-session", "other"))
    handle = (await client.post("seals", json={"event_id": anchor})).json()
    await memory.forget_chat_message_source(
        user_id=CANONICAL_LOCAL_USER,
        session_id="session-1",
        message_id="message-first" if anchor == "first" else "answer-id",
        turn_id="turn-first",
        source="chat",
        event_type="UserMessage" if anchor == "first" else "AIResponse",
    )
    assert (await client.get("events/other/around")).status_code == 200
    assert (await client.get(f"events/{survivor}/around")).status_code == 404
    shelf = (await client.post("seals/list", json={})).json()["items"]
    assert len(shelf) == 1 and shelf[0]["seal_id"] == handle["seal_id"]
    assert (await client.post("seals/open", json=handle)).json()["content"] == content
    if survivor == "first":
        assert (await client.post("seals/chat/read", json=MESSAGE)).json() == handle
    assert (await client.post("seals/release", json=handle)).status_code == 200
    assert (await client.get(f"events/{anchor}/around")).status_code == 404
    assert (await client.get(f"events/{survivor}/around")).status_code == 200
    async with sqlite_connection_async(memory.memory_db_path) as db:
        assert not await db.execute_fetchall("SELECT 1 FROM timeline_seal_members")


@pytest.mark.parametrize("arrival", ["late", "archived", "recovered"])
async def test_survivor_stays_private_until_last_turn_member_is_forgotten(album, arrival):
    client, memory = album
    if arrival == "archived":
        await memory.l1.store(_reply())
        await memory._archive_l1_event(await memory.l1.get_event("answer"), archived_at=1800000000)
        await memory.l1.mark_deleted("answer")
    handle = (await client.post("seals", json={"event_id": "first"})).json()
    if arrival == "late":
        result = await memory.ingest_event(_reply())
        assert result["l1_written"]
    if arrival == "recovered":
        await memory.l1.store(_reply())
        async with sqlite_connection_async(memory.memory_db_path) as db:
            await db.execute("DELETE FROM timeline_seal_members")
            await db.commit()
        await repair_sealed_turns(memory)
        await repair_sealed_turns(memory)
    assert (await snapshot(memory)).events == {"first", "answer"}
    governance = SourceReadGovernance(memory)
    assert not await governance.visible(
        await governance.capture(),
        source_type="chat",
        source_item_id="answer-id",
        occurred_at=1720000000.0,
        event_ids=["answer"],
        historical=True,
    )
    await _forget(memory, "first")
    assert (await snapshot(memory)).events == {"answer"}
    assert (await client.get("events/answer/around")).status_code == 404
    assert (await client.post("seals/open", json=handle)).json()[
        "content"
    ] == "reply quoting the owner"
    await _forget(memory, "answer")
    assert not (await snapshot(memory)).events
    assert (await client.post("seals/open", json=handle)).status_code == 404
    async with sqlite_connection_async(memory.memory_db_path) as db:
        for table in ("timeline_seal_members", "timeline_seals"):
            assert not await db.execute_fetchall(f"SELECT 1 FROM {table}")


async def test_reanchoring_checks_device_eligibility_again(album):
    client, memory = album
    await memory.l1.store(replace(_reply(), metadata_json={"local_only": True}))
    client.headers["x-magi-client-id"] = "paired"
    handle = (await client.post("seals", json={"event_id": "first"})).json()
    await _forget(memory, "first")
    assert not (await client.post("seals/list", json={})).json()["items"]
    for operation in ("open", "release"):
        assert (await client.post("seals/" + operation, json=handle)).status_code == 404
    client.headers["x-magi-client-id"] = "local-owner"
    assert (await client.get("events/answer/around")).status_code == 404
    assert (await client.post("seals/open", json=handle)).status_code == 200


async def test_deleting_secondary_first_never_keeps_its_id_or_reuses_another_owner(album):
    client, memory = album
    await memory.l1.store(_reply())
    await memory.l1.store(replace(_reply(key="unrelated"), user_id="different-owner"))
    handle = (await client.post("seals", json={"event_id": "first"})).json()
    assert (await snapshot(memory)).events == {"first", "answer"}
    await _forget(memory, "answer")
    assert (await snapshot(memory)).events == {"first"}
    assert (await client.post("seals/open", json=handle)).json()["content"] == "a cup of coffee"
    await _forget(memory, "first")
    assert not (await snapshot(memory)).turns
