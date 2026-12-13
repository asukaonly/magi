"""Public API integration with isolated real L1 and memory_shared stores."""

from dataclasses import replace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.l2.experiences.curation_drafts import DraftStore
from memory.test_durable_forgetting import _build_memory, _event


@pytest_asyncio.fixture
async def timeline(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(
        _build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]),
        prefix="/api/timeline",
    )
    try:
        for key in ("one", "two", "other"):
            await memory.l1.store(
                replace(
                    _event(key, content=f"work {key}"),
                    user_id=CANONICAL_LOCAL_USER,
                    source="browser",
                    metadata_json={"local_only": key == "two"},
                )
            )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test/api/timeline/",
            headers={"x-magi-client-id": "local-owner"},
        ) as client:
            yield client, memory
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_read_full_membership_with_page_and_device_scope(timeline):
    client, memory = timeline
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    times = {"one": 10, "two": 11}
    draft = await store.create_draft("create", {}, times)
    assert (await client.get("drafts")).json()["items"][0]["draft_id"] == draft
    selection = (await client.get(f"drafts/{draft}")).json()
    key = await store.confirm(draft, selection["revision"], "confirm", times)
    assert (await client.get("experiences")).json()["items"][0]["experience_id"] == key
    path = f"experiences/{key}"
    url = path + "/evidence"
    page = (await client.get(url, params={"limit": 1})).json()
    assert page["version"] == (await client.get(path)).json()["version"]
    assert page["items"][0]["event_id"] == "one"
    assert (await client.get(url, params={"cursor": page["next_cursor"]})).json()["items"][0][
        "event_id"
    ] == "two"
    assert (await client.get(url, params={"cursor": "altered"})).status_code in {404, 409}
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.get(path)).status_code == 404
    assert (await client.get(url)).status_code == 404
    assert (await client.get("experiences")).json()["items"] == []
    client.headers.clear()
    assert (await client.get(path)).status_code == 403
