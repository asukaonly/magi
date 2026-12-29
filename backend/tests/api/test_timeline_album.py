"""Exercise the filtered product routes, governed L1 and offline provider transport."""

from dataclasses import replace
from types import SimpleNamespace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from _shared.memory_model_transport import summary_transport
from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.core.sqlite import sqlite_connection_async
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.application_errors import MemoryApplicationError
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.memory.shared_clear import clear_shared_structured_memory
from magi.timeline.album.curator import _resolve
from memory.test_durable_forgetting import _build_memory, _event

MONTH = {"month": "2024-07", "timezone": "Asia/Shanghai"}
CHAT = dict(MONTH, include_chat=True)
MESSAGE = {"session_id": "session-1", "message_id": "message-first"}


@pytest_asyncio.fixture
async def album(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        for key, content, metadata in (
            ("first", "a cup of coffee", {}),
            ("second", "there was a cat", {}),
            ("private", "restricted note", {"exclude_from_llm": True, "local_only": True}),
        ):
            await memory.l1.store(
                replace(
                    _event(key, message_id="message-" + key, content=content),
                    user_id=CANONICAL_LOCAL_USER,
                    metadata_json=metadata,
                )
            )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test/",
            headers={"x-magi-client-id": "local-owner"},
        ) as client:
            yield client, memory
    finally:
        await memory.shutdown()


async def test_keep_is_idempotent_content_free_and_separate_from_model_consent(album):
    client, memory = album
    assert (await client.post("keeps", json=MESSAGE)).json() == {"kept": False}
    for keep in (True, True, None):
        result = await client.post("keeps", json=dict(MESSAGE, keep=keep))
        assert result.status_code == 200, result.text
        assert result.json() == {"kept": True}
    async with sqlite_connection_async(memory.memory_db_path) as db:
        assert [
            tuple(row) for row in await db.execute_fetchall("SELECT * FROM timeline_keeps")
        ] == [(CANONICAL_LOCAL_USER, "first", 1720000000.0)]
    items = (await client.post("album", json=MONTH)).json()["items"]
    assert [(p["kind"], p["event_id"]) for p in items] == [("saved", "first")]
    async with summary_transport() as (pool, bodies):
        memory.scenario_llm_pool = pool
        assert (await client.post("album", json=dict(MONTH, intent="prepare"))).json()[
            "offer"
        ] is None
        assert not bodies
    for _ in range(2):
        assert (await client.post("keeps", json=dict(MESSAGE, keep=False))).json() == {
            "kept": False
        }
    assert not (await client.post("album", json=MONTH)).json()["items"]
    assert len((await client.post("album", json=CHAT)).json()["items"]) == 3


async def test_keep_requires_exact_owner_projection_and_visible_device(album):
    client, memory = album
    await memory.l1.store(
        replace(
            _event("ai", message_id="answer", author_type="assistant"), user_id=CANONICAL_LOCAL_USER
        )
    )
    client.headers["x-magi-client-id"] = "paired"
    for update in (
        {"message_id": "answer"},
        {"session_id": "another"},
        {"message_id": "message-private"},
    ):
        result = await client.post("keeps", json={**MESSAGE, **update, "keep": True})
        assert result.status_code == 404
    for update in ({"text": "injected"}, {"message_id": " "}, {"keep": 1}, {"user_id": "x"}):
        assert (await client.post("keeps", json={**MESSAGE, **update})).status_code == 422
    client.headers.clear()
    assert (await client.post("keeps", json=MESSAGE)).status_code == 403


@pytest.mark.parametrize("withdraw", ["tombstone", "clear"])
async def test_keep_released_with_original(album, withdraw):
    client, memory = album
    assert (await client.post("keeps", json=dict(MESSAGE, keep=True))).status_code == 200
    if withdraw == "clear":
        await clear_shared_structured_memory(memory.memory_db_path)
    else:
        async with sqlite_connection_async(memory.memory_db_path) as db:
            await db.execute(
                "INSERT INTO memory_source_event_tombstones VALUES ('first','forget',1)"
            )
            await db.commit()
        assert (await client.post("keeps", json=MESSAGE)).status_code == 404
        assert not (await client.post("album", json=MONTH)).json()["items"]
    async with sqlite_connection_async(memory.memory_db_path) as db:
        assert not await db.execute_fetchall("SELECT 1 FROM timeline_keeps")


async def test_album_scope_and_read_do_not_trigger_a_model(album):
    client, memory = album
    memory.scenario_llm_pool = SimpleNamespace(get=lambda *_: pytest.fail("unexpected model"))
    result = await client.post("album", json=MONTH)
    assert result.status_code == 200 and not result.json()["items"]
    assert result.headers["cache-control"] == "no-store"
    for value in (
        {"intent": "select"},
        {"token": "x" * 42},
        {"month": "2024-19"},
        {"timezone": "../etc"},
        {"user_id": "user"},
        {"include_chat": 1},
        {"import_job_id": "import"},
    ):
        assert (await client.post("album", json={**MONTH, **value})).status_code == 422
    result = await client.post("album", json=CHAT)
    assert {item["event_id"] for item in result.json()["items"]} == {"first", "second", "private"}
    client.headers["x-magi-client-id"] = "paired"
    assert "restricted note" not in (await client.post("album", json=CHAT)).text
    client.headers.clear()
    assert (await client.post("album", json=CHAT)).status_code == 403


async def test_approval_is_single_use_and_returns_only_existing_originals(album):
    client, memory = album
    async with summary_transport(replies=['{"picks":["R2"]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        response = await client.post("album", json=dict(CHAT, intent="prepare"))
        assert response.json()["items"] == [] and not bodies
        offer = response.json()["offer"]
        assert offer["count"] == 2 and not offer["local"]
        assert "fixture-model" in offer["recipient"] and "http" not in offer["recipient"]
        cmd = dict(CHAT, intent="compare", token=offer["token"])
        result = await client.post("album", json=cmd)
        assert result.status_code == 200, result.text
        assert [p["text"] for p in result.json()["items"]] == ["there was a cat"]
        assert len(result.json()["comparison"]) == 2
        assert "a cup of coffee" in bodies[0] and "restricted note" not in bodies[0]
        assert "message-first" not in bodies[0] and "session-1" not in bodies[0]
        assert (await client.post("album", json=cmd)).status_code == 409
        assert len(bodies) == 1


async def test_withdrawal_of_unselected_input_blocks_publication(album, monkeypatch):
    client, memory = album
    async with summary_transport(replies=['{"picks":["R2"]}']) as (pool, bodies):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(CHAT, intent="prepare"))).json()["offer"]
        transport = pool.get("auxiliary")._client._client
        send = transport.send

        async def withdraw(*args, **kwargs):
            reply = await send(*args, **kwargs)
            await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
                "less", ["first"], None
            )
            return reply

        monkeypatch.setattr(transport, "send", withdraw)
        response = await client.post(
            "album", json=dict(CHAT, intent="select", token=offer["token"])
        )
        assert len(bodies) == 1 and "a cup of coffee" in bodies[0]
        assert response.status_code == 409 and "there was a cat" not in response.text


@pytest.mark.parametrize("change", ["recipient", "source", "client", "scope"])
async def test_changed_scope_fails_before_any_send(album, change):
    client, memory = album
    async with summary_transport() as (pool, bodies), summary_transport(local=True) as (other, out):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(CHAT, intent="prepare"))).json()["offer"]
        command = dict(CHAT, intent="select", token=offer["token"])
        if change == "recipient":
            memory.scenario_llm_pool = other
        if change == "source":
            await OrganizationStore(memory.memory_db_path, CANONICAL_LOCAL_USER).respond(
                "less", ["first"], None
            )
        if change == "client":
            client.headers["x-magi-client-id"] = "paired"
        if change == "scope":
            command["photos"] = [{"source": "photos", "connection_id": "library"}]
        assert (await client.post("album", json=command)).status_code == 409
        assert not bodies and not out


async def test_import_reading_uses_confirmed_batch_dates_and_respects_deletion(album, tmp_path):
    from magi.memory.history_imports.service import HistoryImportService
    from magi.memory.history_imports.store import HistoryImportStore

    client, memory = album
    service = HistoryImportService(
        store=HistoryImportStore(db_path=memory.memory_db_path), memory=memory
    )
    try:
        first = tmp_path / "2024-07-03.md"
        first.write_text("这是在老家院子里拍下的第一张照片。", encoding="utf-8")
        undated = tmp_path / "no-date.md"
        undated.write_text("不应该使用文件的修改时间来替我回忆。", encoding="utf-8")
        second = tmp_path / "2024-07-06.md"
        second.write_text("这是另一次导入的手记。", encoding="utf-8")
        preview = await service.preview_markdown_paths([str(first), str(undated)])
        scope = {"job_id": preview.job_id, "timezone": CHAT["timezone"]}
        assert (await client.post("album/imports", json=scope)).status_code == 404
        for job in [preview, await service.preview_markdown_paths([str(second)])]:
            await service.confirm(
                job_id=job.job_id,
                confirm_personal_writing=True,
                included_source_ids=job.included_source_ids,
            )
        result = await client.post("album/imports", json=scope)
        assert result.status_code == 200, result.text
        assert result.json()["months"] == ["2024-07"]
        assert "照片" not in result.text
        selection = dict(CHAT, import_job_id=preview.job_id)
        view = await client.post("album", json=selection)
        assert [item["text"] for item in view.json()["items"]] == [
            first.read_text(encoding="utf-8")
        ]
        other = await client.post("album", json=dict(selection, month="2024-08"))
        assert other.json()["items"] == []
        await service.delete(preview.job_id)
        assert (await client.post("album/imports", json=scope)).status_code == 404
        assert (await client.post("album", json=selection)).status_code == 404
    finally:
        await service.stop()


async def test_album_photos_are_account_bound_and_never_sent_to_the_selector(album):
    from api.test_timeline_experiences import _photo_metadata

    client, memory = album
    await memory.l1.store(
        replace(
            _event("photo", content="a private caption"),
            source="photos",
            metadata_json=_photo_metadata("photo"),
            user_id=CANONICAL_LOCAL_USER,
        )
    )
    account = {"source": "photos", "connection_id": "library"}
    for photos in ([], [dict(account, connection_id="another")]):
        result = (await client.post("album", json=dict(MONTH, photos=photos))).json()
        assert not result["items"] and result["photo_accounts"] == [account]
    result = await client.post("album", json=dict(MONTH, photos=[account]))
    image = result.json()["items"][0]["photo"]
    assert image["asset_ref"].startswith("source-object://photo.")
    assert "private-object" not in result.text and "private-resource" not in result.text
    async with summary_transport() as (pool, bodies):
        memory.scenario_llm_pool = pool
        preview = await client.post("album", json=dict(MONTH, photos=[account], intent="prepare"))
        assert preview.json()["offer"] is None and not bodies


@pytest.mark.parametrize(
    "raw",
    [
        {"picks": ["R1"], "caption": "invented"},
        {"picks": ["R0"]},
        {"picks": ["R1", "R1"]},
        {"picks": [True]},
        {"picks": "R1"},
        {"picks": [1, 2, 3, 4, 5]},
        {},
    ],
)
def test_reject_invalid_provider_contract(raw):
    with pytest.raises(MemoryApplicationError):
        _resolve(raw, {"R1": object()})
