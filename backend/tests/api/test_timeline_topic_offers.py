"""Cross-day offers use real event memberships and the public timeline router."""

from dataclasses import replace

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from magi.api.routers.memory import dependencies
from magi.api.routers.timeline import timeline_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from memory.test_durable_forgetting import _build_memory, _event

START = 1704103200
DAY = 86400
CALENDAR = {"start": START - 60, "end": START + 7 * DAY, "timezone": "Asia/Shanghai"}


@pytest_asyncio.fixture
async def reader(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(_build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]))
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test/",
            headers={"x-magi-client-id": "local-owner"},
        ) as client:
            yield client, memory
    finally:
        await memory.shutdown()


async def _record(
    memory, key, day, text, *, source="chrome_history", private=False, entity="grammar", url=None
):
    await memory.l1.store(
        replace(
            _event(key, content=text, timestamp=START + DAY * day),
            user_id=CANONICAL_LOCAL_USER,
            source=source,
            metadata_json={
                "local_only": private,
                "source_connection_id": "account",
                "activity_snapshot": {
                    "title": text,
                    "provenance": {
                        "profile": "main",
                        "canonical_url": url or f"https://example.org/{key}",
                        "visit_id": key,
                    },
                },
            },
        )
    )
    if entity:
        await memory.l1.write_event_entities([(key, f"topic:{entity}", "topic", 1.0)])


def _selection(card):
    return {
        k: card[k]
        for k in ("event_ids", "input_fingerprint", "suggestion_id", "target_experience_id")
    }


@pytest.mark.asyncio
async def test_period_topic_requires_visible_direct_pairs_and_explicit_commit(reader):
    client, memory = reader
    await _record(memory, "guide", 0, "Japanese grammar guide", private=True)
    await _record(memory, "particles", 1, "Japanese grammar particles", source="manual_entry")
    await _record(memory, "train", 2, "Train tickets", source="manual_entry")
    await _record(memory, "later", 9, "Japanese grammar review")
    assert not (
        await client.get("suggestions", params=CALENDAR, headers={"x-magi-client-id": "paired"})
    ).json()["items"]
    [topic] = (await client.get("suggestions", params=CALENDAR)).json()["items"]
    assert topic["reason"] == "topic" and topic["event_ids"] == ["guide", "particles"]
    assert [window["anchor_id"] for window in topic["comparison"]] == topic["event_ids"]
    assert not (await client.get("drafts")).json()["items"]
    payload = {**_selection(topic), "time_start": CALENDAR["start"], "time_end": CALENDAR["end"]}
    assert (
        await client.post(
            "drafts",
            json={
                **payload,
                "idempotency_key": "expand",
                "include_related": True,
            },
        )
    ).status_code == 400
    draft = (await client.post("drafts", json={**payload, "idempotency_key": "review"})).json()
    assert not (await client.get("experiences")).json()["items"]
    path = f"drafts/{draft['draft_id']}/commit"
    command = {"expected_revision": draft["revision"], "idempotency_key": "accept"}
    await client.post("revisit-feedback", json={"action": "less", "event_ids": ["particles"]})
    assert not (await client.get("suggestions", params=CALENDAR)).json()["items"]
    assert (await client.post(path, json=command)).status_code == 409
    await client.post(
        "revisit-feedback",
        json={
            "action": "undo",
            "feedback_kind": "less",
            "event_ids": ["particles"],
        },
    )
    assert (await client.post(path, json=command)).json()["source_event_ids"] == [
        "guide",
        "particles",
    ]
    assert not (await client.get("suggestions", params=CALENDAR)).json()["items"]


@pytest.mark.asyncio
async def test_related_update_only_appends_unsaved_originals_to_open_ongoing_story(reader):
    client, memory = reader
    await _record(memory, "guide", 0, "Japanese grammar guide", private=True)
    seed = (
        await client.post("drafts", json={"event_ids": ["guide"], "idempotency_key": "start"})
    ).json()
    story = (
        await client.post(
            f"drafts/{seed['draft_id']}/commit",
            json={
                "expected_revision": seed["revision"],
                "idempotency_key": "create",
            },
        )
    ).json()
    target = {"target_experience_id": story["experience_id"]}
    await _record(memory, "early", -1, "Japanese grammar background")
    await _record(memory, "notes", 1, "Japanese grammar notes", source="manual_entry")
    assert not (
        await client.get("suggestions", params=target, headers={"x-magi-client-id": "paired"})
    ).json()["items"]
    [topic] = (await client.get("suggestions", params=target)).json()["items"]
    assert topic["reason"] == "related_update" and topic["event_ids"] == ["notes"]
    draft = (
        await client.post("drafts", json={**_selection(topic), "idempotency_key": "review"})
    ).json()
    updated = (
        await client.post(
            f"drafts/{draft['draft_id']}/commit",
            json={
                "expected_revision": draft["revision"],
                "idempotency_key": "save",
            },
        )
    ).json()
    assert updated["experience_id"] == story["experience_id"]
    assert updated["source_event_ids"] == ["guide", "notes"]
    assert not (await client.get("suggestions", params=target)).json()["items"]
    result = await client.post(
        "experiences/apply",
        json={
            "experience_id": updated["experience_id"],
            "action": "remove",
            "event_ids": ["notes"],
            "expected_structure_revision": updated["structure_revision"],
            "expected_decision_revision": updated["decision_revision"],
            "idempotency_key": "remove",
        },
    )
    assert result.status_code == 200
    assert not (await client.get("suggestions", params=target)).json()["items"]
    await _record(memory, "more", 2, "Japanese grammar insights")
    assert (await client.get("suggestions", params=target)).json()["items"][0]["event_ids"] == [
        "more"
    ]
    removed = (await client.get(f"experiences/{updated['experience_id']}")).json()
    result = await client.post(
        "experiences/apply",
        json={
            "experience_id": removed["experience_id"],
            "action": "complete",
            "expected_structure_revision": removed["structure_revision"],
            "expected_decision_revision": removed["decision_revision"],
            "idempotency_key": "complete",
        },
    )
    assert result.status_code == 200
    assert not (await client.get("suggestions", params=target)).json()["items"]


@pytest.mark.asyncio
async def test_topic_never_chains_unrelated_originals_through_one_shared_record(reader):
    client, memory = reader
    await _record(memory, "guide", 0, "Japanese grammar guide")
    await _record(memory, "notes", 1, "Japanese grammar guide guitar tuning handbook")
    await memory.l1.write_event_entities([("notes", "topic:music", "topic", 1.0)])
    await _record(memory, "music", 2, "Guitar tuning handbook", entity="music")
    [topic] = (await client.get("suggestions", params=CALENDAR)).json()["items"]
    assert topic["event_ids"] in (["guide", "notes"], ["notes", "music"])
    await client.post("revisit-feedback", json={"action": "dismiss", "event_ids": ["notes"]})
    assert not (await client.get("suggestions")).json()["items"]


@pytest.mark.asyncio
async def test_bare_home_pages_and_shared_site_templates_never_establish_a_topic(reader):
    client, memory = reader
    await _record(memory, "home", 0, "Japanese grammar guide", url="https://example.com/")
    await _record(memory, "locale", 1, "Japanese grammar charts", url="https://example.com/en")
    await _record(memory, "guide", 2, "Japanese grammar notes")
    await _record(memory, "a-list", 3, "Public repository issues · owner/topic-a", entity="repos")
    await _record(memory, "b-list", 4, "Public repository issues · owner/topic-b", entity="repos")
    assert not (await client.get("suggestions", params=CALENDAR)).json()["items"]


@pytest.mark.asyncio
async def test_unbounded_sample_respects_history_page_limit():
    from magi.timeline.experiences.topic_offers import _sample

    calls = []

    class History:
        async def page(self, *, limit, cursor, **kwargs):
            calls.append((limit, cursor))
            return [{}] * limit, str(len(calls)), False

    assert len(await _sample(History(), None, START)) == 240
    assert calls == [(100, None), (100, "1"), (40, "2")]


@pytest.mark.asyncio
async def test_local_vectors_need_corroboration_outside_a_repeated_browser_suffix(
    reader, monkeypatch
):
    client, memory = reader

    async def vectors(events, *, query):
        assert not query
        return {row["event_id"]: [[1.0, 0.01]] for row in events}, None

    monkeypatch.setattr(memory.l1, "history_vectors", vectors)
    await _record(memory, "trail", 0, "River trail_Example Videos Portal", entity=None)
    await _record(memory, "violin", 1, "Violin lessons_Example Videos Portal", entity=None)
    assert not (await client.get("suggestions", params=CALENDAR)).json()["items"]
    await _record(memory, "guide", 2, "Japanese grammar guide", entity=None)
    await _record(memory, "exercises", 3, "Japanese grammar exercises", entity=None)
    [topic] = (await client.get("suggestions", params=CALENDAR)).json()["items"]
    assert topic["event_ids"] == ["guide", "exercises"]


@pytest.mark.asyncio
async def test_feedback_during_ranking_suppresses_inflight_offer(reader, monkeypatch):
    from magi.memory.l2.experiences.organization import OrganizationStore
    from magi.timeline.experiences import topic_offers

    client, memory = reader
    await _record(memory, "guide", 0, "Japanese grammar guide")
    await _record(memory, "notes", 1, "Japanese grammar notes")
    store = OrganizationStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
    compare = topic_offers.related_pairs

    async def compare_then_dismiss(history, events):
        pairs = await compare(history, events)
        assert pairs
        await store.respond("dismiss", ["guide"], None)
        return pairs

    monkeypatch.setattr(topic_offers, "related_pairs", compare_then_dismiss)
    assert not (await client.get("suggestions", params=CALENDAR)).json()["items"]
