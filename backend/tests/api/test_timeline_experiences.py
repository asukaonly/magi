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
from magi.media.objects import EventImage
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
    card = (await client.get("experiences")).json()["items"][0]
    assert card["experience_id"] == key
    assert card["chapter_titles"] == []
    assert "cover_candidates" not in card
    assert card["latest_evidence"]["event_id"] == "two"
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


def _photo_metadata(ref):
    return {
        "source_plugin_id": "photo-library",
        "source_connection_id": "library",
        "source_id": "photos",
        "source_object_id": f"private-object-{ref}",
        "source_object_version": "v1",
        "source_evidence_ref": {
            "connection_id": "library",
            "version": "v1",
            "resource_id": f"private-resource-{ref}",
        },
        "media_object": {"kind": "image", "role": "photo", "location": "Kyoto"},
    }


@pytest.mark.asyncio
async def test_experience_images_recheck_manual_owner_and_excluded_members(timeline):
    from magi.memory.l2.experiences.authority import experience_cards
    from magi.memory.manual_entries import ManualEntry, ManualEntryStore, ManualEntryAssetStore
    from magi.memory.manual_entries.l1_projector import _build_memory_event
    from magi.memory.personal_history import PersonalHistory

    client, memory = timeline
    store = ManualEntryStore(db_path=memory.memory_db_path)
    refs = [
        ManualEntryAssetStore.reference_for(data, content_type="image/png")
        for data in (b"z", b"a", b"not owned")
    ]
    entry = ManualEntry(
        entry_id="note",
        created_at=1_720_000_010,
        event_at=1_720_000_010,
        body="Afternoon walk",
        location_label="Garden",
        attachments=[refs[0], refs[1], refs[0], "file:///outside", refs[2]],
    )
    note = _build_memory_event(entry, predecessor_event_id=None)
    await memory.l1.store(note)
    await store.create(replace(entry, l1_event_id=note.event_id, attachments=entry.attachments[:-1]))
    for key in ("photo", "stale"):
        metadata = _photo_metadata(key)
        if key == "stale":
            metadata["source_evidence_ref"]["version"] = "v0"
        await memory.l1.store(replace(
            _event(key), source="photos", metadata_json=metadata, user_id=CANONICAL_LOCAL_USER,
        ))
    draft = (await client.post("drafts", json={
        "event_ids": ["photo", "stale", note.event_id], "idempotency_key": "create",
    })).json()
    assert "cover_candidates" not in draft and "asset_ref" not in draft["evidence"][0]
    item = (await client.post(f"drafts/{draft['draft_id']}/commit", json={
        "expected_revision": draft["revision"], "idempotency_key": "commit",
    })).json()
    path = f"experiences/{item['experience_id']}"
    images = item["cover_candidates"]
    assert images == item["reading_sections"][0]["images"]
    assert images == (await client.get("experiences")).json()["items"][0]["cover_candidates"]
    assert images[:-1] == [
        {
            "event_id": note.event_id, "asset_ref": ref, "source": "manual_entry",
            "timestamp": entry.event_at, "location": "Garden",
        }
        for ref in refs[:2]
    ]
    assert EventImage.event_for_ref(images[-1]["asset_ref"]) == "photo"
    assert images[-1]["connection_id"] == "library"
    assert images[-1]["location"] == "Kyoto"
    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    cards = await experience_cards(history, event_ids=["photo"])
    assert cards and "asset_ref" not in str(cards) and "cover_candidates" not in str(cards)
    assert "asset_ref" not in (await client.get(path + "/evidence")).text
    assert (await client.post("experiences/apply", json={
        "action": "remove", "event_ids": ["photo"], "experience_id": item["experience_id"],
        "expected_structure_revision": item["structure_revision"],
        "expected_decision_revision": item["decision_revision"], "idempotency_key": "remove",
    })).status_code == 200
    removed = (await client.get(path)).json()
    assert removed["excluded_event_ids"] == ["photo"]
    assert removed["cover_candidates"] == images[:-1]
    assert removed["reading_sections"][0]["images"] == images[:-1]
    assert await store.request_delete(entry.entry_id, requested_at=entry.event_at + 1)
    gated = (await client.get(path)).json()
    assert "cover_candidates" not in gated and "images" not in gated["reading_sections"][0]
    assert "cover_candidates" not in (await client.get("experiences")).json()["items"][0]


@pytest.mark.asyncio
async def test_explicit_draft_to_confirmed_experience(timeline, monkeypatch):
    client, _ = timeline
    assert (
        await client.post("drafts", json={"query_text": "nonexistent", "idempotency_key": "empty"})
    ).status_code == 404
    command = {"event_ids": ["one", "two"], "idempotency_key": "create"}
    first = (await client.post("drafts", json=command)).json()
    path = f"drafts/{first['draft_id']}"
    assert first["title"] == "" and set(first["event_ids"]) == {"one", "two"}
    assert (await client.post("drafts", json=command)).json() == first
    assert (
        await client.post("drafts", json={**command, "event_ids": ["other"]})
    ).status_code == 409
    assert (
        await client.patch(path, json={"title": "A", "idempotency_key": "edit"})
    ).status_code == 428
    updated = (
        await client.patch(
            path,
            json={
                "title": "A",
                "event_ids": ["one"],
                "expected_revision": first["revision"],
                "idempotency_key": "edit",
            },
        )
    ).json()
    assert (
        await client.post(
            path + "/cover",
            data={"expected_revision": str(first["revision"])},
            files={"file": ("x.png", b"x", "image/png")},
        )
    ).status_code == 409
    assert (
        await client.post(
            path + "/commit",
            json={"expected_revision": first["revision"], "idempotency_key": "save"},
        )
    ).status_code == 409
    commit = {"expected_revision": updated["revision"], "idempotency_key": "save"}
    result = (await client.post(path + "/commit", json=commit)).json()
    assert result["source_event_count"] == 1 and result["display_title"] == "A"
    assert (await client.post(path + "/commit", json=commit)).json() == result
    assert (await client.get(path)).status_code == 404
    key = result["experience_id"]
    url = f"experiences/{key}"
    updated = (
        await client.patch(
            url, json={"user_note": "Work", "expected_revision": result["annotation_revision"]}
        )
    ).json()
    assert updated["user_note"] == "Work"
    assert (
        await client.patch(
            url, json={"user_note": "old", "expected_revision": result["annotation_revision"]}
        )
    ).status_code == 409
    assert (await client.patch(url, json={"user_cover_asset_ref": "foreign"})).status_code == 422

    def action(item, name):
        return {
            "action": name,
            "experience_id": key,
            "expected_structure_revision": item["structure_revision"],
            "expected_decision_revision": item["decision_revision"],
            "idempotency_key": name,
        }

    assert (await client.post("experiences/apply", json=action(updated, "hide"))).status_code == 200
    assert (await client.get(url)).status_code == 404
    hidden = (await client.get(url, params={"include_hidden": True})).json()
    assert hidden["status"] == "hidden"
    assert (await client.post(path + "/commit", json=commit)).status_code == 404
    assert (
        await client.post("experiences/apply", json=action(hidden, "unhide"))
    ).status_code == 200
    current = (await client.get(url)).json()
    assert (
        await client.post("experiences/apply", json=action(current, "delete"))
    ).status_code == 400
    for _ in range(2):
        assert (
            await client.post(
                "experiences/apply", json={**action(current, "delete"), "confirmed": True}
            )
        ).status_code == 200
    assert (await client.get(url)).status_code == 404
    assert (await client.get("events/one/around")).status_code == 200
    assert (await client.post(path + "/commit", json=commit)).status_code == 404


@pytest.mark.asyncio
async def test_query_draft_is_private_and_discardable(timeline):
    client, _ = timeline
    draft = (
        await client.post("drafts", json={"query_text": "work", "idempotency_key": "query"})
    ).json()
    assert set(draft["event_ids"]) == {"one", "two", "other"}
    path = f"drafts/{draft['draft_id']}"
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.get(path)).status_code == 404
    assert (await client.get("drafts")).json()["items"] == []
    client.headers["x-magi-client-id"] = "local-owner"
    assert (
        await client.request("DELETE", path, json={"expected_revision": draft["revision"]})
    ).status_code == 200
    assert (await client.get("drafts")).json()["items"] == []


async def add_visit(memory, day, index):
    await memory.l1.store(
        replace(
            _event(f"visit-{day}-{index}", content=f"Resource {index}"),
            timestamp=1704103200 + day * 86400 + index,
            user_id=CANONICAL_LOCAL_USER,
            source="chrome_history",
            metadata_json={
                "source_connection_id": "default",
                "projection": {"recall": {
                    "scope": "main", "key": "research", "kind": "url", "relation": "reading",
                }},
                "activity_snapshot": {
                    "provenance": {
                        "profile": "main",
                        "canonical_url": "https://example.org/research",
                        "visit_id": f"{day}-{index}",
                    }
                },
            },
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["hide", "complete", "dismiss", "less"])
async def test_suppressed_observation_cannot_bridge_unrelated_visits(timeline, action):
    client, memory = timeline
    for day in (0, 14, 28):
        await add_visit(memory, day, 0)
    assert len((await client.get("suggestions")).json()["items"]) == 1
    middle = "visit-14-0"
    if action in {"hide", "complete"}:
        store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
        seed = await store.create_draft("open", {}, {middle: 1})
        version = (await store.read_draft(seed))["revision"]
        key = await store.confirm(seed, version, "save", {middle: 1})
        target = await store.read(key)
        assert (await client.get("suggestions")).json()["items"][0]["reason"] == "continuation"
        result = await client.post("experiences/apply", json={
            "experience_id": key,
            "action": action,
            "expected_structure_revision": target["structure_revision"],
            "expected_decision_revision": target["decision_revision"],
            "idempotency_key": "change",
        })
    else:
        result = await client.post(
            "revisit-feedback", json={"action": action, "event_ids": [middle]}
        )
    assert result.status_code == 200, result.text
    assert not (await client.get("suggestions?start=1")).json()["items"]
    assert bool((await client.get("suggestions")).json()["items"]) == (action == "less")


@pytest.mark.asyncio
async def test_organization_is_reversible_and_requires_confirmation(timeline):
    client, memory = timeline
    assert not (await client.get("organization")).json()["model_enabled"]
    for day in (1, 0):
        for index in range(9):
            await add_visit(memory, day, index)
    response = await client.get("suggestions")
    assert response.status_code == 200, response.text
    card = response.json()["items"][0]
    status = (await client.get("organization")).json()
    assert status["updated_at"] is None
    assert (await client.post("organization", json={"refresh": True})).json()["status"] == "ready"
    assert (await client.get("suggestions")).json()["items"] == [card]
    assert card["reason"] == "url" and len(card["event_ids"]) == 18
    assert (await client.get("experiences")).json()["items"] == []
    assert (
        await client.post(
            "revisit-feedback", json={"event_ids": card["event_ids"], "action": "less"}
        )
    ).status_code == 200
    assert (await client.get("suggestions")).json()["items"] == [card]
    calendar = {"start": card["time_start"], "end": card["time_end"] + 1}
    assert not (await client.get("suggestions", params=calendar)).json()["items"]
    decisions = (await client.get("suggestions?dismissed=true")).json()["items"]
    assert (
        decisions[0]["feedback_kind"] == "less" and decisions[0]["event_ids"] == card["event_ids"]
    )
    await client.post(
        "revisit-feedback", json={"event_ids": card["event_ids"], "action": "dismiss"}
    )
    await client.post(
        "revisit-feedback",
        json={"event_ids": card["event_ids"], "action": "undo", "feedback_kind": "dismiss"},
    )
    assert (await client.get("suggestions")).json()["items"] == [card]
    assert not (await client.get("suggestions", params=calendar)).json()["items"]
    await client.post(
        "revisit-feedback",
        json={"event_ids": card["event_ids"], "action": "undo", "feedback_kind": "less"},
    )
    assert (await client.get("suggestions", params=calendar)).json()["items"] == [card]

    def choose(card, request_id):
        return {
            **{
                k: card[k]
                for k in ("event_ids", "input_fingerprint", "target_experience_id", "suggestion_id")
            },
            "idempotency_key": request_id,
        }

    async def save(card, request_id):
        draft = (await client.post("drafts", json=choose(card, request_id))).json()
        return (
            await client.post(
                f"drafts/{draft['draft_id']}/commit",
                json={
                    "expected_revision": draft["revision"],
                    "idempotency_key": request_id + "-save",
                },
            )
        ).json()

    item = await save(card, "open")
    assert item["source_event_count"] == 18
    for index in range(9):
        await add_visit(memory, 2, index)
    assert (await client.post("drafts", json=choose(card, "stale"))).status_code == 409
    delta = (await client.get("suggestions")).json()["items"][0]
    assert delta["target_experience_id"] == item["experience_id"] and len(delta["event_ids"]) == 9
    final = await save(delta, "join")
    assert final["experience_id"] == item["experience_id"] and final["source_event_count"] == 27
    assert not (await client.get("suggestions")).json()["items"]
    assert (await client.post("organization", json={"enabled": False})).json()[
        "status"
    ] == "disabled"
    assert not (await client.get("suggestions")).json()["items"]
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.post("organization", json={"model_enabled": True})).status_code == 403


@pytest.mark.asyncio
async def test_model_preview_is_budgeted_private_and_revision_bound(timeline, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from magi.memory.l3 import curated_reviews as review
    from magi.timeline.experiences.scheduler import OrganizationSchedule

    client, memory = timeline
    adapter = SimpleNamespace(base_url="https://example.org", model_name="test")
    memory.scenario_llm_pool = SimpleNamespace(get=lambda scenario: adapter)
    budget = SimpleNamespace(check=AsyncMock(return_value=SimpleNamespace(allowed=True)))
    monkeypatch.setattr(review, "get_background_llm_budget_guard", lambda: budget)
    bridge = SimpleNamespace(
        chat_response=AsyncMock(
            return_value=SimpleNamespace(content='{"content":"work", "evidence":["E1"]}')
        )
    )
    monkeypatch.setattr(review, "LLMProviderBridge", lambda adapter: bridge)

    async def create(event):
        draft = (
            await client.post("drafts", json={"event_ids": [event], "idempotency_key": event})
        ).json()
        return (
            await client.post(
                f"drafts/{draft['draft_id']}/commit",
                json={"expected_revision": draft["revision"], "idempotency_key": event + "-commit"},
            )
        ).json()

    def command(item, action, key):
        return {
            "action": action,
            "idempotency_key": key,
            "expected_structure_revision": item["structure_revision"],
            "expected_decision_revision": item["decision_revision"],
        }

    item = await create("one")
    url = "experiences/" + item["experience_id"]
    endpoint = url + "/review"
    request = command(item, "request", "generate")
    assert (await client.post(endpoint, json=request)).status_code == 400
    await client.post("organization", json={"model_enabled": True})
    local = await create("two")
    assert (
        await client.post(
            "experiences/" + local["experience_id"] + "/review",
            json=command(local, "request", "local"),
        )
    ).status_code == 404
    first = await client.post(endpoint, json=request)
    assert first.status_code == 200, first.text
    assert (await client.post(endpoint, json=request)).json() == first.json()
    assert (await client.get(url)).json()["review_status"] == "queued"
    bridge.chat_response.assert_not_awaited()
    scheduler = OrganizationSchedule(memory)
    await scheduler.handle(None)
    current = (await client.get(url)).json()
    assert current["review_status"] == "ready", current
    assert current["review_preview"]["content"] == "work" and not current["experience_review"]
    assert current["review_preview"]["preview_id"] == first.json()["task_id"]
    accept = {**command(current, "accept", "adopt"), "preview_id": first.json()["task_id"]}
    assert (await client.post(endpoint, json={**accept, "preview_id": "wrong"})).status_code == 409
    assert (await client.post(endpoint, json=accept)).status_code == 200
    saved = (await client.get(url)).json()
    assert saved["experience_review"]["content"] == "work"
    assert (await client.post(endpoint, json=command(saved, "request", "again"))).status_code == 200
    assert (await client.post(endpoint, json=command(saved, "reject", "remove"))).status_code == 200
    await scheduler.handle(None)
    latest = (await client.get(url)).json()
    assert (
        latest["review_rejected"]
        and not latest["experience_review"]
        and latest["review_status"] == "idle"
    )
    bridge.chat_response.assert_awaited_once()
    budget.check.return_value = SimpleNamespace(allowed=False)
    await client.post(endpoint, json=command(latest, "request", "blocked"))
    await scheduler.handle(None)
    assert (await client.get(url)).json()["review_status"] == "failed"
    bridge.chat_response.assert_awaited_once()
    budget.check.return_value = SimpleNamespace(allowed=True)
    bridge.chat_response.return_value = SimpleNamespace(
        content='{"content":"forged","evidence":["E7"]}'
    )
    await client.post(endpoint, json=command(latest, "request", "badref"))
    await scheduler.handle(None)
    assert (await client.get(url)).json()["review_status"] == "failed"
    assert bridge.chat_response.await_count == 2

    async def late(**kwargs):
        response = await client.patch(
            url,
            json={
                "user_note": "Actually a work trip",
                "expected_revision": latest["annotation_revision"],
            },
        )
        assert response.status_code == 200
        return SimpleNamespace(content='{"content":"vacation","evidence":["E1"]}')

    bridge.chat_response.side_effect = late
    await client.post(endpoint, json=command(latest, "request", "late"))
    await scheduler.handle(None)
    final = (await client.get(url)).json()
    assert final["review_status"] == "idle" and not final.get("review_preview")
    assert final["user_note"] == "Actually a work trip"


@pytest.fixture
def cover_store(timeline, tmp_path, monkeypatch):
    from magi.memory.assets.sqlite_references import SqliteAssetReferenceRepository
    from magi.memory.manual_entries.asset_store import ManualEntryAssetStore
    from magi.timeline.service import TimelineService

    _, memory = timeline
    media = tmp_path / "media"
    assets = ManualEntryAssetStore(media_root=media)
    memory.asset_references = SqliteAssetReferenceRepository(
        memory.memory_db_path, assets=assets
    )
    service = TimelineService(memory, manual_entry_asset_store=assets)
    monkeypatch.setattr(dependencies, "_resolve_manual_entry_asset_store", lambda: assets)
    monkeypatch.setattr("magi.api.routers.timeline.get_timeline_service", lambda: service)
    return assets


@pytest.mark.asyncio
async def test_cover_rechecks_device_access_to_all_possible_owners(timeline, cover_store):
    from urllib.parse import quote

    client, memory = timeline
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    private = {"one": 10.0, "two": 20.0}
    ref = cover_store.store_bytes(b"private", content_type="image/png")
    path = "asset/" + quote(ref, safe="")
    changes = {"user_cover_asset_ref": ref}
    remote = {"x-magi-client-id": "paired"}
    key = await store.create_draft("new", {}, private)
    draft = await store.read_draft(key)
    await store.edit(key, draft["revision"], changes, private)
    assert (await client.get(path)).content == b"private"
    assert (await client.get(path, headers=remote)).status_code == 404
    draft = await store.read_draft(key)
    await store.confirm(key, draft["revision"], "confirm", private)
    assert (await client.get(path)).content == b"private"
    assert (await client.get(path, headers=remote)).status_code == 404
    shared = await store.create_draft("shared", {}, {"one": 10.0})
    draft = await store.read_draft(shared)
    await store.edit(shared, draft["revision"], changes, {"one": 10.0})
    assert (await client.get(path, headers=remote)).content == b"private"
    await store.discard(shared, (await store.read_draft(shared))["revision"])
    assert (await client.get(path, headers=remote)).status_code == 404
    client.headers.clear()
    assert (await client.get(path)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize("committed", [False, True])
async def test_conflicting_cover_upload_drops_only_unowned_bytes(
    timeline,
    cover_store,
    monkeypatch,
    committed,
):
    from magi.timeline.experiences.application import Curation

    client, _ = timeline
    draft = (
        await client.post("drafts", json={"event_ids": ["one"], "idempotency_key": "create"})
    ).json()
    path = f"drafts/{draft['draft_id']}"
    revision_field = "revision"
    if committed:
        saved = (
            await client.post(
                path + "/commit",
                json={"expected_revision": draft["revision"], "idempotency_key": "save"},
            )
        ).json()
        path = f"experiences/{saved['experience_id']}"
        revision_field = "annotation_revision"

    async def upload(data):
        revision = (await client.get(path)).json()[revision_field]
        return await client.post(
            path + "/cover",
            data={"expected_revision": str(revision)},
            files={"file": ("cover.png", data, "image/png")},
        )

    first = await upload(b"current")
    assert first.status_code == 200
    current = first.json()["user_cover_asset_ref"]
    assert cover_store.has_asset(current)
    method = "annotate" if committed else "edit"
    save = getattr(Curation, method)

    async def changed_while_uploading(workflow, key, expected, edits):
        ref = edits["user_cover_asset_ref"]
        assert cover_store.has_asset(ref)
        await save(workflow, key, expected, {"user_note": f"newer decision {ref}"})
        return await save(workflow, key, expected, edits)

    monkeypatch.setattr(Curation, method, changed_while_uploading)
    assert (await upload(b"rejected")).status_code == 409
    rejected = cover_store.reference_for(b"rejected", content_type="image/png")
    assert not cover_store.has_asset(rejected)
    assert (await upload(b"current")).status_code == 409
    assert cover_store.has_asset(current)
    assert (await client.get(path)).json()["user_cover_asset_ref"] == current


@pytest.mark.asyncio
async def test_interrupted_cover_upload_retries_failed_reclamation(
    timeline,
    cover_store,
    monkeypatch,
):
    import asyncio
    from magi.memory.manual_entries.asset_store import ManualEntryAssetStore

    _, memory = timeline
    owners = memory.asset_references

    async def busy(*args):
        raise OSError("Temporary storage failure")

    with monkeypatch.context() as context:
        context.setattr(ManualEntryAssetStore, "release", busy)
        with pytest.raises(asyncio.CancelledError):
            async with owners.cover_upload(b"pending", content_type="image/png") as ref:
                assert cover_store.has_asset(ref)
                raise asyncio.CancelledError
    assert cover_store.has_asset(ref)
    await owners.reclaim_displaced_images()
    assert not cover_store.has_asset(ref)


@pytest.mark.asyncio
async def test_private_target_protects_the_entire_draft_on_a_paired_device(timeline):
    client, memory = timeline
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    seed = await store.create_draft("seed", {}, {"two": 2})
    target = await store.confirm(
        seed, (await store.read_draft(seed))["revision"], "target", {"two": 2}
    )
    command = {"event_ids": ["one"], "target_experience_id": target, "idempotency_key": "open"}
    draft = (await client.post("drafts", json=command)).json()
    path = "drafts/" + draft["draft_id"]
    saved = (
        await client.patch(
            path,
            json={
                "expected_revision": draft["revision"],
                "idempotency_key": "note",
                "user_note": "Private",
            },
        )
    ).json()
    version = {"expected_revision": saved["revision"]}
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.get("drafts")).json()["items"] == []
    assert (await client.get(path)).status_code == 404
    assert (await client.post("drafts", json=command)).status_code == 404
    assert (
        await client.patch(
            path, json={**version, "target_experience_id": None, "idempotency_key": "detach"}
        )
    ).status_code == 404
    assert (
        await client.post(path + "/commit", json={**version, "idempotency_key": "commit"})
    ).status_code == 404
    assert (await client.request("DELETE", path, json=version)).status_code == 404
    client.headers["x-magi-client-id"] = "local-owner"
    assert (await client.get(path)).json() == saved


@pytest.mark.asyncio
async def test_suggestion_must_still_match_at_confirmation(timeline):
    client, memory = timeline
    for day in (0, 1):
        await add_visit(memory, day, 0)
    card = (await client.get("suggestions")).json()["items"][0]
    selection = {k: card[k] for k in ("event_ids", "suggestion_id", "input_fingerprint")}
    draft = (await client.post("drafts", json={**selection, "idempotency_key": "first"})).json()
    url = "drafts/" + draft["draft_id"] + "/commit"
    confirm = {"expected_revision": draft["revision"], "idempotency_key": "save"}
    await client.post(
        "revisit-feedback", json={"event_ids": card["event_ids"], "action": "dismiss"}
    )
    assert (await client.post(url, json=confirm)).status_code == 409
    await client.post(
        "revisit-feedback",
        json={"event_ids": card["event_ids"], "action": "undo", "feedback_kind": "dismiss"},
    )
    await add_visit(memory, 2, 0)
    assert (await client.post(url, json=confirm)).status_code == 409
    assert (await client.get("experiences")).json()["items"] == []
    assert (await client.get("drafts")).json()["items"][0]["draft_id"] == draft["draft_id"]
    assert draft["suggestion"] and not draft["target_changed"]
    path = f"drafts/{draft['draft_id']}"
    recheck = {
        "idempotency_key": "recheck", "manual": True, "target_experience_id": None,
        "event_ids": draft["event_ids"], "expected_revision": draft["revision"],
        "user_note": "Keep my wording",
    }
    invalid = await client.patch(path, json={**recheck, "event_ids": ["other"]})
    assert invalid.status_code in (400, 422)
    manual = (await client.patch(path, json=recheck)).json()
    assert not manual["suggestion"] and manual["event_ids"] == draft["event_ids"]
    assert (await client.patch(path, json=recheck)).json() == manual
    assert (await client.post(url, json=confirm)).status_code == 409
    final = (await client.post(url, json={**confirm, "expected_revision": manual["revision"]})).json()
    assert final["source_event_count"] == 2 and final["user_note"] == "Keep my wording"


@pytest.mark.asyncio
async def test_dismissed_continuation_can_be_restored_after_completion(timeline):
    client, memory = timeline
    for day in (0, 1):
        await add_visit(memory, day, 0)
    card = (await client.get("suggestions")).json()["items"][0]
    draft = (
        await client.post(
            "drafts", json={"event_ids": card["event_ids"], "idempotency_key": "open"}
        )
    ).json()
    item = (
        await client.post(
            f"drafts/{draft['draft_id']}/commit",
            json={"expected_revision": draft["revision"], "idempotency_key": "create"},
        )
    ).json()
    await add_visit(memory, 2, 0)
    delta = (await client.get("suggestions")).json()["items"][0]
    assert delta["reason"] == "continuation" and len(delta["event_ids"]) == 1
    assert delta["target_experience_title"] == item["display_title"]
    scoped = await client.get("suggestions", params={"target_experience_id": item["experience_id"]})
    assert scoped.json()["items"] == [delta]
    other = await client.get("suggestions", params={"target_experience_id": "other"})
    assert not other.json()["items"]
    feedback = {"action": "dismiss", "event_ids": delta["event_ids"]}
    assert (await client.post("revisit-feedback", json=feedback)).status_code == 200
    await client.post(
        "experiences/apply",
        json={
            "experience_id": item["experience_id"],
            "action": "complete",
            "expected_structure_revision": item["structure_revision"],
            "expected_decision_revision": item["decision_revision"],
            "idempotency_key": "done",
        },
    )
    decisions = (await client.get("suggestions?dismissed=true")).json()["items"]
    assert [(d["event_ids"], d["feedback_kind"]) for d in decisions] == [
        (delta["event_ids"], "dismiss")
    ]
    assert (
        await client.post("revisit-feedback", json={**feedback, "action": "undo"})
    ).status_code == 400
    await client.post(
        "revisit-feedback", json={**feedback, "action": "undo", "feedback_kind": "dismiss"}
    )
    assert not (await client.get("suggestions?dismissed=true")).json()["items"]


@pytest.mark.asyncio
async def test_feedback_history_pages_older_decisions_without_shifting_on_insert(timeline):
    client, memory = timeline
    for day in range(5):
        await add_visit(memory, day, 0)
        response = await client.post(
            "revisit-feedback", json={"action": "dismiss", "event_ids": [f"visit-{day}-0"]}
        )
        assert response.status_code == 200
    url = "suggestions?dismissed=true"
    first = (await client.get(url)).json()
    assert [r["event_ids"] for r in first["items"]] == [[f"visit-{i}-0"] for i in (4, 3, 2)]
    cursor = first["next_cursor"]
    assert cursor
    await client.post("revisit-feedback", json={"action": "less", "event_ids": ["two"]})
    next_page = f"{url}&cursor={cursor}"
    paired = {"x-magi-client-id": "paired"}
    assert (await client.get(next_page, headers=paired)).status_code == 409
    assert (await client.get(url, headers=paired)).json()["items"] == first["items"]
    second = (await client.get(next_page)).json()
    assert [r["event_ids"] for r in second["items"]] == [["visit-1-0"], ["visit-0-0"]]
    assert second["next_cursor"] is None
    undo = {"action": "undo", "event_ids": ["visit-0-0"], "feedback_kind": "dismiss"}
    assert (await client.post("revisit-feedback", json=undo)).status_code == 200
    assert [r["event_ids"] for r in (await client.get(next_page)).json()["items"]] == [["visit-1-0"]]


@pytest.mark.asyncio
async def test_calendar_draft_keeps_its_feedback_scope_at_confirmation(timeline):
    client, memory = timeline
    for day in (0, 1):
        await add_visit(memory, day, 0)
    first = (await client.get("suggestions")).json()["items"][0]
    start = first["time_start"]
    await client.post("revisit-feedback", json={"action": "less", "event_ids": first["event_ids"]})
    for day in (2, 3):
        await add_visit(memory, day, 0)
    card = (await client.get("suggestions", params={"start": start})).json()["items"][0]
    assert card["event_ids"] == ["visit-2-0", "visit-3-0"]
    assert len((await client.get("suggestions")).json()["items"][0]["event_ids"]) == 4
    selection = {k: card[k] for k in ("event_ids", "suggestion_id", "input_fingerprint")}
    draft = (
        await client.post(
            "drafts", json={**selection, "time_start": start, "idempotency_key": "open"}
        )
    ).json()
    url = f"drafts/{draft['draft_id']}/commit"
    confirm = {"expected_revision": draft["revision"], "idempotency_key": "confirm"}
    feedback = {"action": "less", "event_ids": card["event_ids"]}
    await client.post("revisit-feedback", json=feedback)
    assert (await client.post(url, json=confirm)).status_code == 409
    await client.post(
        "revisit-feedback", json={**feedback, "action": "undo", "feedback_kind": "less"}
    )
    saved = await client.post(url, json=confirm)
    assert saved.status_code == 200, saved.text
    assert saved.json()["source_event_count"] == 2


@pytest.mark.asyncio
async def test_discovery_checks_the_live_watermark_without_advancing_it(timeline, monkeypatch):
    from unittest.mock import AsyncMock

    from magi.core.persistence_errors import PersistenceUnavailableError
    from magi.scheduler.contracts import ScheduledTargetType
    from magi.timeline.experiences import suggestions

    client, memory = timeline
    ready = (await client.post("organization", json={"refresh": True})).json()
    assert ready["status"] == "ready" and ready["pending"] == 0
    await add_visit(memory, 0, 0)
    scheduler = AsyncMock()
    scheduler.get_schedule.return_value.target_type = ScheduledTargetType.TIMELINE_ORGANIZATION
    monkeypatch.setattr(suggestions, "require_scheduler_service", lambda: scheduler)
    for availability in ("paused", "unavailable"):
        scheduler.get_schedule_availability.return_value = availability
        stalled = (await client.get("organization")).json()
        assert stalled["status"] == "failed" and stalled["pending"] == 1
        assert stalled["failure"] == "scheduler_unavailable"
    scheduler.get_schedule_availability.return_value = "enabled"
    running = (await client.get("organization")).json()
    assert running["status"] == "running" and running["pending"] == 1
    assert running["updated_at"] == ready["updated_at"]
    assert (await client.get("organization")).json() == running
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.get("organization")).json()["pending"] == 0
    client.headers["x-magi-client-id"] = "local-owner"
    scheduler.get_schedule.return_value = None
    assert (await client.get("organization")).json()["status"] == "failed"
    assert (await client.post("organization", json={"refresh": True})).json()["status"] == "ready"

    async def offline():
        raise PersistenceUnavailableError("History unavailable")

    with monkeypatch.context() as context:
        context.setattr(memory.l1, "history_watermark", offline)
        assert (await client.get("organization")).json()["status"] == "failed"
    assert (await client.get("organization")).json()["status"] == "ready"


@pytest.mark.asyncio
async def test_deleting_private_target_detaches_uncommitted_draft_without_broadening_access(timeline):
    client, memory = timeline
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    seed = await store.create_draft("seed", {}, {"two": 2})
    target = await store.confirm(seed, (await store.read_draft(seed))["revision"], "target", {"two": 2})
    draft = (await client.post("drafts", json={
        "event_ids": ["one"], "target_experience_id": target, "idempotency_key": "join",
    })).json()
    path = "drafts/" + draft["draft_id"]
    old = (await client.patch(path, json={
        "title": "Keep my title", "user_note": "My note", "expected_revision": draft["revision"],
        "idempotency_key": "edit",
    })).json()
    item = await store.read(target)
    response = await client.post("experiences/apply", json={
        "action": "delete", "confirmed": True, "experience_id": target, "idempotency_key": "delete",
        "expected_decision_revision": item["decision_revision"],
        "expected_structure_revision": item["structure_revision"],
    })
    assert response.status_code == 200
    assert (await client.post(path + "/commit", json={
        "expected_revision": old["revision"], "idempotency_key": "old",
    })).status_code == 409
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.get(path)).status_code == 404
    assert not (await client.get("drafts")).json()["items"]
    client.headers["x-magi-client-id"] = "local-owner"
    saved = (await client.get(path)).json()
    assert saved["target_experience_id"] is None and saved["revision"] > old["revision"]
    assert saved["title"] == "Keep my title" and saved["user_note"] == "My note"
    result = (await client.post(path + "/commit", json={
        "expected_revision": saved["revision"], "idempotency_key": "new",
    })).json()
    assert result["experience_id"] != target and result["source_event_count"] == 1


@pytest.mark.asyncio
async def test_pin_keeps_continuation_valid_and_eligibility_changes_require_recheck(timeline):
    client, memory = timeline
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    seed = await store.create_draft("open", {}, {"one": 1})
    key = await store.confirm(seed, (await store.read_draft(seed))["revision"], "save", {"one": 1})
    join = {"target_experience_id": key, "event_ids": ["other"], "idempotency_key": "join"}
    draft = (await client.post("drafts", json=join)).json()
    path = f"drafts/{draft['draft_id']}"
    target = await store.read(key)
    await store.annotate(key, target["annotation_revision"], {"user_pinned": True})
    assert not (await client.get(path)).json()["target_changed"]
    item = (await client.post(path + "/commit", json={
        "expected_revision": draft["revision"], "idempotency_key": "continue",
    })).json()
    assert item["user_pinned"] and item["source_event_count"] == 2
    draft = (await client.post("drafts", json={**join, "idempotency_key": "more", "event_ids": ["two"]})).json()
    path = f"drafts/{draft['draft_id']}"
    await store.annotate(key, item["annotation_revision"], {"user_note": "New context"})
    assert (await client.get(path)).json()["target_changed"]
    assert (await client.post(path + "/commit", json={
        "expected_revision": draft["revision"], "idempotency_key": "new",
    })).status_code == 409
    updated = (await client.patch(path, json={
        "expected_revision": draft["revision"], "idempotency_key": "detach", "manual": True,
        "event_ids": ["two"], "target_experience_id": None,
    })).json()
    assert not updated["target_changed"] and updated["target_experience_id"] is None


@pytest.mark.asyncio
async def test_read_chapters_beyond_first_page_without_relaxing_authority(timeline):
    client, memory = timeline
    times = {"two": 1_720_000_000.0}
    for i in range(1, 108):
        ref = f"event-{i}"
        times[ref] = times["two"] + i
        await memory.l1.store(
            replace(
                _event(ref, timestamp=times[ref], content=f"Record {i}"),
                user_id=CANONICAL_LOCAL_USER,
                source="photos" if i in {12, 13, 101} else "browser",
                metadata_json=_photo_metadata(ref) if i in {12, 13, 101} else {},
            )
        )
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    draft = await store.create_draft("long", {}, times)
    key = await store.confirm(draft, (await store.read_draft(draft))["revision"], "commit", times)
    path = f"experiences/{key}"
    item = (await client.get(path)).json()
    refs = list(times)
    chapters = [
        {"chapter_id": "start", "title": "Start", "event_ids": refs[:51]},
        {"chapter_id": "end", "title": "End", "event_ids": refs[51:-1][::-1]},
    ]
    result = await client.post(
        "experiences/apply",
        json={
            "action": "chapters",
            "experience_id": key,
            "chapters": chapters,
            "expected_structure_revision": item["structure_revision"],
            "expected_decision_revision": item["decision_revision"],
            "idempotency_key": "assign",
        },
    )
    assert result.status_code == 200
    card = (await client.get("experiences")).json()["items"][0]
    assert card["chapter_titles"] == ["Start", "End"]
    assert card["latest_evidence"]["event_id"] == refs[-1]
    detail = (await client.get(path, params={"focus_event_id": refs[102]})).json()
    sections = detail["reading_sections"]
    assert [s["count"] for s in sections] == [51, 56, 1]
    assert card["cover_candidates"] == detail["cover_candidates"]
    assert [img["event_id"] for img in card["cover_candidates"]] == [refs[12], refs[13], refs[101]]
    assert sections[0]["images"] == card["cover_candidates"][:2]
    assert sections[1]["images"] == card["cover_candidates"][2:]
    assert "images" not in sections[2]
    assert "private-resource" not in str(detail) and "private-object" not in str(card)
    assert refs[12] not in {r["event_id"] for r in sections[0]["records"]}
    assert detail["source_event_ids"] == refs
    assert [r["event_id"] for r in sections[1]["records"]] == [
        refs[51], refs[69], refs[88], refs[102], refs[-2]
    ]
    assert sections[-1]["chapter_id"] is None
    assert "work other" not in (await client.get(path, params={"focus_event_id": "other"})).text

    url = path + "/evidence"
    first = (await client.get(url, params={"chapter_id": "end"})).json()
    assert [r["event_id"] for r in first["items"]] == refs[51:101]
    cursor = first["next_cursor"]
    second = (await client.get(url, params={"chapter_id": "end", "cursor": cursor})).json()
    assert [r["event_id"] for r in second["items"]] == refs[101:-1]
    assert second["next_cursor"] is None
    focused = await client.get(url, params={"chapter_id": "end", "focus_event_id": refs[102]})
    assert focused.json() == second
    assert first["previous_cursor"] is None
    previous = await client.get(url, params={"chapter_id": "end", "cursor": second["previous_cursor"]})
    assert previous.json() == first
    assert (await client.get(url, params={"chapter_id": "start", "focus_event_id": refs[102]})).status_code == 404
    assert (await client.get(url, params={"cursor": cursor, "focus_event_id": refs[102]})).status_code == 422
    assert (await client.get(url, params={"cursor": cursor})).status_code == 409
    assert (
        await client.get(url, params={"chapter_id": "start", "cursor": cursor})
    ).status_code == 409
    assert (await client.get(url, params={"chapter_id": "unknown"})).status_code == 404
    assert (
        await client.get(url, params={"chapter_id": "end", "unassigned": True})
    ).status_code == 422
    unassigned = (await client.get(url, params={"unassigned": True})).json()
    assert [r["event_id"] for r in unassigned["items"]] == [refs[-1]]
    client.headers["x-magi-client-id"] = "paired"
    assert (await client.get(url, params={"chapter_id": "end"})).status_code == 404
    assert (await client.get(path, params={"focus_event_id": refs[102]})).status_code == 404
    assert (await client.get("experiences")).json()["items"] == []


@pytest.mark.asyncio
async def test_comparison_contains_only_permitted_context_and_never_adds_neighbors(timeline):
    client, memory = timeline
    for day in (0, 1):
        await add_visit(memory, day, 0)
        for index, name in ((-2, "earlier"), (-1, "music"), (1, "later")):
            await memory.l1.store(
                replace(
                    _event(f"{day}-{name}", content=f"{name} detail"),
                    timestamp=1704103200 + day * 86400 + index * 60,
                    user_id=CANONICAL_LOCAL_USER,
                    source="browser",
                    metadata_json={"local_only": name == "music"},
                )
            )
    params = {"start": 1704103000, "end": 1704200000, "timezone": "Asia/Shanghai"}
    items = (await client.get("suggestions", params=params)).json()["items"]
    card = items[0]
    assert card["event_ids"] == ["visit-0-0", "visit-1-0"]
    assert [day["anchor_id"] for day in card["comparison"]] == card["event_ids"]
    assert [r["event_id"] for r in card["comparison"][0]["records"]] == [
        "0-earlier",
        "0-music",
        "visit-0-0",
        "0-later",
    ]
    assert "metadata_json" not in str(card)
    assert not (await client.get("suggestions")).json()["items"][0].get("comparison")
    assert (
        await client.get("suggestions", params={**params, "timezone": "bad"})
    ).status_code == 422
    await client.post("revisit-feedback", json={"event_ids": ["0-earlier"], "action": "less"})
    client.headers["x-magi-client-id"] = "paired"
    result = await client.get("suggestions", params=params)
    assert "music" not in result.text and "0-earlier" not in result.text
    assert len(result.json()["items"][0]["comparison"]) == 2
    result = await client.get("suggestions", params={**params, "start": 1704103300})
    assert "comparison" not in result.json()["items"][0]


@pytest.mark.asyncio
async def test_period_story_requires_full_authority_and_uses_real_chapters(timeline, monkeypatch):
    from magi.api.routers import timeline as timeline_routes
    from magi.timeline.service import TimelineService

    client, memory = timeline
    monkeypatch.setattr(timeline_routes, "get_timeline_service", lambda: TimelineService(memory))
    base = 1704103200
    for index, name in enumerate(("Eizan", "River", "Song")):
        await memory.l1.store(
            replace(
                _event(name, content=name),
                timestamp=base + index * 86400,
                user_id=CANONICAL_LOCAL_USER,
                source="chrome_history",
                metadata_json={"activity_snapshot": {"title": name, "summary": name}},
            )
        )
    draft = (
        await client.post(
            "drafts", json={"event_ids": ["Eizan", "River", "two"], "idempotency_key": "open"}
        )
    ).json()
    item = (
        await client.post(
            f"drafts/{draft['draft_id']}/commit",
            json={"expected_revision": draft["revision"], "idempotency_key": "save"},
        )
    ).json()
    key = item["experience_id"]
    chapter = {
        "action": "chapters",
        "chapters": [{"chapter_id": "a", "title": "Along the river", "event_ids": ["River"]}],
        "experience_id": key,
        "expected_structure_revision": item["structure_revision"],
        "expected_decision_revision": item["decision_revision"],
        "idempotency_key": "edit",
    }
    assert (await client.post("experiences/apply", json=chapter)).status_code == 200
    params = {"start": base - 60, "end": base + 3 * 86400, "scale": "week", "timezone": "UTC"}
    review = (await client.get("viewport", params=params)).json()["period_review"]["reading"]
    assert review["detail"]["event_id"] == "Song"
    assert review["stories"][0]["experience_id"] == key
    moments = review["stories"][0]["moments"]
    assert [r["title"] for r in moments] == ["Eizan", "River"]
    assert moments[-1]["chapter"] == "Along the river"
    assert "metadata" not in str(review)
    await client.post("revisit-feedback", json={"event_ids": ["Song"], "action": "less"})
    assert (await client.get("viewport", params=params)).json()["period_review"]["reading"][
        "detail"
    ] is None
    client.headers["x-magi-client-id"] = "paired"
    review = (await client.get("viewport", params=params)).json()["period_review"]["reading"]
    assert review["stories"] == []


@pytest.mark.asyncio
async def test_draft_titles_follow_selection_and_target_members_are_scoped(timeline):
    client, memory = timeline
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    times = {"one": 10, "two": 11}
    seed = await store.create_draft("create", {}, times)
    key = await store.confirm(seed, (await store.read_draft(seed))["revision"], "save", times)
    item = (await client.get(f"experiences/{key}")).json()
    assert (
        await client.post(
            "experiences/apply",
            json={
                "action": "remove",
                "experience_id": key,
                "event_ids": ["two"],
                "expected_structure_revision": item["structure_revision"],
                "expected_decision_revision": item["decision_revision"],
                "idempotency_key": "remove",
            },
        )
    ).status_code == 200
    draft = (
        await client.post(
            "drafts",
            json={
                "event_ids": ["one", "two", "other"],
                "idempotency_key": "edit",
            },
        )
    ).json()
    path = f"drafts/{draft['draft_id']}"
    assert draft["target_members"] == {"existing": [], "excluded": []}
    assert draft["source_event_count"] == 3
    assert (await client.get("drafts")).json()["items"][0]["source_event_count"] == 3
    assert (
        draft["title"] == "" and draft["display_title"] == draft["evidence"][0]["content_preview"]
    )
    for index, (selection, count) in enumerate([(["one", "two"], 0), (["two", "other", "one"], 1)]):
        draft = (
            await client.patch(
                path,
                json={
                    "event_ids": selection,
                    "target_experience_id": key,
                    "expected_revision": draft["revision"],
                    "idempotency_key": f"mixed-{index}",
                },
            )
        ).json()
        (summary,) = (await client.get("drafts")).json()["items"]
        assert draft["source_event_count"] == summary["source_event_count"] == count
        assert "event_ids" not in summary and "target_members" not in summary
        if count:
            assert summary["display_title"] == draft["display_title"] == "work other"
    updated = (
        await client.patch(
            path,
            json={
                "event_ids": ["other"],
                "target_experience_id": key,
                "expected_revision": draft["revision"],
                "idempotency_key": "target",
            },
        )
    ).json()
    assert updated["target_members"] == {"existing": ["one"], "excluded": ["two"]}
    assert updated["title"] == "" and updated["display_title"] == "work other"
    assert (await client.get("drafts")).json()["items"][0]["display_title"] == updated[
        "display_title"
    ]
    assert (await client.get("drafts", headers={"x-magi-client-id": "paired"})).json()[
        "items"
    ] == []
    committed = (
        await client.post(
            path + "/commit",
            json={
                "expected_revision": updated["revision"],
                "idempotency_key": "add",
            },
        )
    ).json()
    assert set(committed["source_event_ids"]) == {"one", "other"}
    assert set(committed["excluded_event_ids"]) == {"two"}


@pytest.mark.asyncio
async def test_short_experience_returns_all_originals_without_title_rewrite(timeline):
    client, _ = timeline
    draft = (
        await client.post(
            "drafts",
            json={
                "event_ids": ["one", "two", "other"],
                "idempotency_key": "short",
            },
        )
    ).json()
    detail = (
        await client.post(
            f"drafts/{draft['draft_id']}/commit",
            json={
                "expected_revision": draft["revision"],
                "idempotency_key": "save",
            },
        )
    ).json()
    assert detail["title_correction_status"] == "uncorrected"
    assert detail["display_title"] == draft["display_title"]
    assert [row["event_id"] for row in detail["reading_sections"][0]["records"]] == detail[
        "source_event_ids"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("expand", [False, True])
async def test_calendar_offers_select_only_the_shown_range_unless_explicitly_expanded(timeline, expand):
    client, memory = timeline
    for day in range(4):
        await add_visit(memory, day, 0)
    start, end = 1704103200 + 86400, 1704103200 + 3 * 86400
    response = await client.get("suggestions", params={"start": start, "end": end})
    card = response.json()["items"][0]
    assert card["outside_count"] == 2
    assert card["event_ids"] == ["visit-1-0", "visit-2-0"]
    assert [r["event_id"] for r in card["evidence"]] == card["event_ids"]
    assert card["time_start"] == start and card["time_end"] < end
    selection = {key: card[key] for key in ("event_ids", "suggestion_id", "input_fingerprint")}
    payload = dict(selection, time_start=start, time_end=end, idempotency_key="open-range", include_related=expand)
    draft = (await client.post("drafts", json=payload)).json()
    expected = [f"visit-{day}-0" for day in range(4)] if expand else card["event_ids"]
    assert draft["event_ids"] == expected
    saved = await client.post(
        f"drafts/{draft['draft_id']}/commit",
        json={"expected_revision": draft["revision"], "idempotency_key": "save-range"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["source_event_ids"] == expected


@pytest.mark.asyncio
async def test_portals_do_not_displace_readable_revisits(timeline):
    client, memory = timeline
    for day in range(2):
        await add_visit(memory, day, 0)
        for index, title in enumerate(("Chrome 浏览 · 主页 / X", "收件箱 - private@example.org", "请稍候…")):
            key = f"portal-{day}-{index}"
            await memory.l1.store(replace(
                _event(key, content=title), timestamp=1704103300 + day * 86400 + index,
                user_id=CANONICAL_LOCAL_USER, source="chrome_history",
                metadata_json={"source_connection_id": "default", "projection": {"recall": {
                    "scope": "main", "key": f"page-{index}", "kind": "url", "relation": "reading",
                }}, "activity_snapshot": {
                    "title": title, "provenance": {
                        "profile": "main", "canonical_url": f"https://example.org/page-{index}", "visit_id": key,
                    },
                }},
            ))
    cards = (await client.get("suggestions")).json()["items"]
    assert [card["event_ids"] for card in cards] == [["visit-0-0", "visit-1-0"]]


async def _correct_evidence(memory, event_id):
    import aiosqlite

    async with aiosqlite.connect(memory.memory_db_path) as db:
        await db.execute(
            """INSERT INTO memory_corrections(
            correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
            correction_kind,before_json,source_event_id,created_at
        ) VALUES('fix','request',?,'assertion','target','slot','finger','record_error','{}','two',1)""",
            (CANONICAL_LOCAL_USER,),
        )
        await db.execute("""INSERT INTO memory_correction_evidence_events(correction_id,event_id,target_kind,created_at)
            VALUES('fix',?,'assertion',1)""", (event_id,))
        await db.commit()


@pytest.mark.asyncio
async def test_experience_images_withdraw_on_correction_and_forgetting(timeline, monkeypatch):
    from magi.memory.l2.experiences import curation_reader

    client, memory = timeline
    times = {"one": 1_720_000_000}
    for ref in ("a", "b"):
        times[ref] = times["one"] + 1
        await memory.l1.store(replace(
            _event(ref, timestamp=times[ref]), source="photos",
            metadata_json=_photo_metadata(ref), user_id=CANONICAL_LOCAL_USER,
        ))
    store = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    seed = await store.create_draft("start", {}, times)
    key = await store.confirm(seed, (await store.read_draft(seed))["revision"], "save", times)
    path = f"experiences/{key}"
    fetch = memory.l1.fetch_events
    reads = []

    async def track_reads(ids, **kwargs):
        reads.append(set(ids))
        return await fetch(ids, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(memory.l1, "fetch_events", track_reads)
        first = (await client.get("experiences")).json()["items"][0]
    assert reads == [set(times)]
    assert [img["event_id"] for img in first["cover_candidates"]] == ["a", "b"]
    project = curation_reader.member_images

    async def correct_during_read(db_path, originals):
        candidates = await project(db_path, originals)
        await _correct_evidence(memory, "a")
        return candidates

    with monkeypatch.context() as patch:
        patch.setattr(curation_reader, "member_images", correct_during_read)
        assert (await client.get(path)).status_code == 409
    corrected = (await client.get(path)).json()
    assert corrected["cover_candidates"] == first["cover_candidates"][1:]
    assert corrected["reading_sections"][0]["images"] == corrected["cover_candidates"]
    assert corrected["reading_sections"][0]["records"][1]["correction_status"] == "later_corrected"
    assert (await client.get("experiences")).json()["items"][0]["cover_candidates"] == corrected["cover_candidates"]
    assert await memory.forget_source_events(["b"]) == 1
    current = (await client.get(path)).json()
    assert current["source_event_ids"] == ["one", "a"]
    assert "cover_candidates" not in current and "images" not in current["reading_sections"][0]
    assert "cover_candidates" not in (await client.get("experiences")).json()["items"][0]


@pytest.mark.asyncio
async def test_default_titles_follow_corrections_without_copying_private_replacements(timeline):
    client, memory = timeline
    draft = (
        await client.post("drafts", json={"event_ids": ["one"], "idempotency_key": "open"})
    ).json()
    path = f"drafts/{draft['draft_id']}"
    assert draft["title_correction_status"] == "uncorrected"
    await _correct_evidence(memory, "one")
    paired = {"x-magi-client-id": "paired"}
    draft_row = (await client.get("drafts", headers=paired)).json()["items"][0]
    assert draft_row["display_title"] == "work one"
    assert draft_row["title_correction_status"] == "later_corrected"
    assert (await client.get(path, headers=paired)).json()[
        "title_correction_status"
    ] == "later_corrected"
    item = (
        await client.post(
            path + "/commit",
            json={
                "expected_revision": draft["revision"],
                "idempotency_key": "save",
            },
        )
    ).json()
    detail_path = f"experiences/{item['experience_id']}"
    search = await client.post("find", headers=paired, json={"query": "work one"})
    assert "work two" not in search.text
    hit, = search.json()["experiences"]
    assert hit["focus_event_id"] == "one" and hit["title_correction_status"] == "later_corrected"
    for response in (
        await client.get("experiences", headers=paired),
        await client.get(detail_path, headers=paired),
    ):
        assert "work two" not in response.text
        value = response.json()
        card = value["items"][0] if "items" in value else value
        assert card["display_title"] == "work one"
        assert card["title_correction_status"] == "later_corrected"
    renamed = (
        await client.patch(
            detail_path,
            json={"user_label": "My own title", "expected_revision": item["annotation_revision"]},
        )
    ).json()
    assert renamed["title_correction_status"] == "uncorrected"
    assert renamed["reading_sections"][0]["records"][0]["correction_status"] == "later_corrected"
    search = await client.post("find", headers=paired, json={"query": "My own title"})
    hit, = search.json()["experiences"]
    assert hit["focus_event_id"] is None and hit["title_correction_status"] == "uncorrected"


@pytest.mark.asyncio
async def test_compact_provider_labels_preserve_original_content_and_authored_titles(timeline):
    client, memory = timeline
    raw = "网易云音乐 听歌 · 夜曲"
    for key, source, title in (
        ("track", "netease_music", raw),
        ("browser", "chrome_history", "Chrome 浏览 · 夜曲"),
        ("note", "manual_entry", raw),
        ("conversation", "chat", raw),
    ):
        await memory.l1.store(
            replace(
                _event(key, content=title),
                user_id=CANONICAL_LOCAL_USER,
                source=source,
                metadata_json={"activity_snapshot": {"title": title}},
            )
        )
    rows = (await client.post("find", json={"query": "夜曲"})).json()["events"]
    matched = {row["event_id"]: row for row in rows}
    assert matched["track"]["title"] == matched["track"]["content"] == raw
    assert matched["track"]["compact_title"] == matched["browser"]["compact_title"] == "夜曲"
    for key in ("note", "conversation"):
        assert matched[key]["title"] == raw and not matched[key].get("compact_title")
    nearby = (await client.get("events/track/around")).json()["anchor"]
    assert nearby["compact_title"] == "夜曲" and nearby["title"] == raw
    draft = (
        await client.post(
            "drafts",
            json={
                "event_ids": ["track"],
                "idempotency_key": "new",
            },
        )
    ).json()
    assert draft["evidence"][0]["compact_title"] == "夜曲"
    assert draft["display_title"] == raw
    path = f"drafts/{draft['draft_id']}"
    renamed = (
        await client.patch(
            path,
            json={
                "title": raw,
                "expected_revision": draft["revision"],
                "idempotency_key": "rename",
            },
        )
    ).json()
    item = (
        await client.post(
            path + "/commit",
            json={
                "expected_revision": renamed["revision"],
                "idempotency_key": "confirm",
            },
        )
    ).json()
    assert item["display_title"] == item["user_label"] == raw
    record = item["reading_sections"][0]["records"][0]
    assert record["content_preview"] == raw and record["compact_title"] == "夜曲"
    url = f"experiences/{item['experience_id']}/evidence"
    assert (await client.get(url)).json()["items"][0] == record


@pytest.mark.asyncio
async def test_future_visits_do_not_establish_a_revisit_or_extend_an_offer(timeline, monkeypatch):
    client, memory = timeline
    for day in range(3):
        await add_visit(memory, day, 0)
    now = 1704103200 + 86400
    monkeypatch.setattr("magi.timeline.experiences.suggestions.time", lambda: now)
    params = {"start": now - 86400, "end": now + 2 * 86400}
    assert (await client.get("suggestions", params=params)).json()["items"] == []
    now += 1
    card, = (await client.get("suggestions", params=params)).json()["items"]
    assert card["event_ids"] == ["visit-0-0", "visit-1-0"]
    assert "outside_count" not in card
    assert (await client.get("suggestions")).json()["items"] == [card]
