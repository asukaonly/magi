"""Exercise the public review router with real L1, an offline SDK and identity gates."""

import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from _shared.album import MONTH, album as album
from _shared.album_sources import instant, page, song
from _shared.memory_model_transport import summary_transport
from magi.identity import CANONICAL_LOCAL_USER
from magi.llm.model_context import ModelContextProfile
from magi.memory.l2.experiences.organization import OrganizationStore

PATH = "album/review"
READ = dict(MONTH, intent="read", read=["chat"])
SHARE = dict(READ, intent="prepare", share=["chat"])


async def _approve(client, scope=SHARE):
    preview = await client.post(PATH, json=scope)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert not data["passages"] and data["offer"] and not data["blocked"], data
    return dict(scope, intent="select", token=data["offer"]["token"])


async def test_read_is_local_and_permissions_are_explicit(album):
    client, memory = album
    memory.scenario_llm_pool = SimpleNamespace(get=lambda *_: pytest.fail("unexpected model"))
    result = await client.post(PATH, json=READ)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    data = result.json()
    assert {g[0]["event_id"] for g in data["passages"]} == {"first", "second", "private"}
    assert data["coverage"] == [
        dict(family="chat", readable=3, shareable=0, partial=False, missing_metadata=0)
    ]
    for forbidden in (
        {"intent": "select"},
        {"intent": "prepare"},
        {"token": "t" * 43},
        {"read": ["browser", "browser"]},
        {"read": []},
        {"read": ["unknown"]},
        {"read": ["git"], "share": ["git"], "intent": "prepare"},
        {"share": ["browser"], "intent": "prepare"},
        {"share": ["chat"]},
        {"photos": []},
        {"import_job_id": "batch"},
        {"user_id": "someone"},
        {"recent_through": "2024-07-31"},
        {"read": ["chat"], "share": ["chat", "chat"], "intent": "prepare"},
    ):
        assert (await client.post(PATH, json={**READ, **forbidden})).status_code == 422
    client.headers["x-magi-client-id"] = "paired"
    assert "restricted note" not in (await client.post(PATH, json=READ)).text
    client.headers.clear()
    assert (await client.post(PATH, json=READ)).status_code == 403
    assert (await client.post(PATH + "/cancel", json={"token": "a" * 43})).status_code == 403


@pytest.mark.parametrize("local", [True, False])
async def test_only_the_previewed_projection_reaches_the_named_adapter(album, local):
    client, memory = album
    await memory.l1.store(
        page(
            "web-id", instant(11), "sensitive-path", host="park.example", title="North park picnic"
        )
    )
    await memory.l1.store(song("song-id", instant(12), "Unshared song"))
    scope = dict(SHARE, read=["chat", "browser", "music"], share=["chat", "browser"])
    async with summary_transport(local=local, replies=['{"passages":[[3,1],[2]]}']) as (
        pool,
        bodies,
    ):
        memory.scenario_llm_pool = pool
        data = (await client.post(PATH, json=scope)).json()
        assert not bodies and not data["passages"]
        assert "a cup of coffee" not in str(data)
        offer = data["offer"]
        assert offer["count"] == 3 and offer["local"] == local
        assert "fixture-model" in offer["recipient"] and "http" not in offer["recipient"]
        assert offer["estimated_tokens"] > 50
        cmd = dict(scope, intent="select", token=offer["token"])
        result = await client.post(PATH, json=cmd)
        assert result.status_code == 200, result.text
        assert [[row["event_id"] for row in g] for g in result.json()["passages"]] == [
            ["first", "web-id"],
            ["second"],
        ]
        assert len(bodies) == 1
        assert "a cup of coffee" in bodies[0] and "North park picnic" in bodies[0]
        for private in (
            "web-id",
            "session-1",
            "restricted note",
            "message-first",
            "Unshared song",
            "park.example",
            "sensitive-path",
            "https://",
        ):
            assert private not in bodies[0]
        assert "1024" in bodies[0]
        assert (await client.post(PATH, json=cmd)).status_code == 409
        assert len(bodies) == 1


async def test_never_silently_shorten_the_input_or_widen_authorization(album, monkeypatch):
    client, memory = album
    from magi.timeline.album import review

    empty = await client.post(PATH, json=dict(SHARE, read=["notes"], share=["notes"]))
    assert empty.json()["blocked"] == "empty"
    async with summary_transport() as (pool, bodies):
        memory.scenario_llm_pool = pool
        adapter = pool.get("auxiliary")
        monkeypatch.setattr(
            adapter, "model_context", ModelContextProfile("x", "y", 100, 30), raising=False
        )
        data = (await client.post(PATH, json=SHARE)).json()
        assert data["blocked"] == "too_large" and not data["offer"]
        read = review.read_materials

        async def truncated(*args):
            material = await read(*args)
            return replace(material, coverage=(replace(material.coverage[0], partial=True),))

        monkeypatch.setattr(review, "read_materials", truncated)
        data = (await client.post(PATH, json=SHARE)).json()
        assert data["blocked"] == "incomplete" and not bodies


@pytest.mark.parametrize("change", ["recipient", "source", "scope", "client", "cancel"])
async def test_changed_inputs_fail_before_transport(album, change):
    client, memory = album
    async with summary_transport() as (pool, bodies), summary_transport(local=True) as (other, out):
        memory.scenario_llm_pool = pool
        cmd = await _approve(client)
        if change == "recipient":
            memory.scenario_llm_pool = other
        elif change == "source":
            await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
                "less", ["first"], None
            )
        elif change == "scope":
            cmd["read"] = ["notes", "chat"]
        elif change == "client":
            client.headers["x-magi-client-id"] = "paired"
        elif change == "cancel":
            assert (
                await client.post(PATH + "/cancel", json={"token": cmd["token"]})
            ).status_code == 204
        assert (await client.post(PATH, json=cmd)).status_code == 409
        assert not bodies and not out


@pytest.mark.parametrize("answer", ['{"passages":[[2]]}', '{"passages":[[999]]}'])
async def test_unselected_withdrawal_stops_repair_and_publication(album, monkeypatch, answer):
    client, memory = album
    async with summary_transport(replies=[answer, '{"passages":[[2]]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        cmd = await _approve(client)
        http = pool.get("auxiliary")._client._client
        send = http.send

        async def withdraw(*args, **kwargs):
            response = await send(*args, **kwargs)
            await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
                "less", ["first"], None
            )
            return response

        monkeypatch.setattr(http, "send", withdraw)
        result = await client.post(PATH, json=cmd)
        assert result.status_code == 409 and "there was a cat" not in result.text
        assert len(bodies) == 1


async def test_wrong_shape_is_repaired_without_echoing_untrusted_text(album):
    client, memory = album
    malformed = json.dumps({"passages": [[1, 1]], "caption": "do not repeat this"})
    async with summary_transport(replies=[malformed, '{"passages":[]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        result = await client.post(PATH, json=await _approve(client))
        assert result.status_code == 200 and result.json()["passages"] == []
        assert len(bodies) == 2 and "do not repeat" not in bodies[1] + result.text


async def test_cancel_stops_an_in_flight_review_without_waiting_for_provider(album, monkeypatch):
    client, memory = album
    async with summary_transport() as (pool, bodies):
        memory.scenario_llm_pool = pool
        cmd = await _approve(client)
        http = pool.get("auxiliary")._client._client
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def wait(*args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        monkeypatch.setattr(http, "send", wait)
        pending = asyncio.create_task(client.post(PATH, json=cmd))
        await asyncio.wait_for(started.wait(), timeout=5)
        cancel = await client.post(PATH + "/cancel", json={"token": cmd["token"]})
        assert cancel.status_code == 204
        assert (await asyncio.wait_for(pending, timeout=5)).status_code == 409
        assert stopped.is_set() and not bodies
