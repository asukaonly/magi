"""Integration tests for /memory/l2/experiences surface."""

from __future__ import annotations

import asyncio
import copy
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers.memory.router import memory_router
from magi.events.events import Event, EventLevel
from magi.memory.event_contracts import normalize_runtime_event

from _shared.memory_api import MemoryApiStub
from _shared.memory_stores import build_memory_store


@pytest.fixture
def public_app_with_mock_memory():
    app = FastAPI()
    app.include_router(
        _build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]),
        prefix="/api/memory",
    )

    def _build(unified_memory):
        return patch(
            "magi.api.routers.memory.dependencies._resolve_unified_memory",
            return_value=unified_memory,
        )

    return app, _build


@pytest.mark.asyncio
async def test_forgotten_episode_seed_exposes_only_status_through_public_routes(
    public_app_with_mock_memory, tmp_path,
):
    app, bind = public_app_with_mock_memory
    memory = build_memory_store(persist_dir=str(tmp_path), enable_l0=False, enable_l4=False)
    await memory.initialize(start_workers=False)
    route = "/api/memory/l2/experience-seeds"
    private = "PRIVATE-ORCHID-LOG"
    user_title = "My independent label"
    seeds: list[str] = []
    try:
        with bind(memory):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://local") as client:
                for episode_id, hint in (("first-episode", None), ("second-episode", user_title)):
                    event_id = f"event-{episode_id}"
                    await memory.l1.store(normalize_runtime_event(Event(
                        type="SOURCE_EVENT", source="journal", event_id=event_id,
                        data={"content": private, "user_id": "local_user"}, level=EventLevel.INFO,
                        timestamp=150.0, correlation_id=event_id,
                    )))
                    await memory.l2.create_episode(
                        episode_id=episode_id, status="active", label=private, summary=private,
                        primary_topic_keys=[private], time_start=100.0, time_end=200.0,
                    )
                    await memory.l2.add_episode_events(episode_id=episode_id, event_ids=[event_id])
                    body: dict[str, object] = {"episode_ids": [episode_id]}
                    if hint:
                        body["title_hint"] = hint
                    created = await client.post(route, json=body)
                    assert created.status_code == 200, created.text
                    assert created.json()["seed"]["title"] == (hint or private)
                    seeds.append(created.json()["seed_id"])
                    if hint:
                        for _ in range(2):
                            rejected = await client.post(f"{route}/{seeds[-1]}/reject")
                            assert rejected.status_code == 200
                            assert rejected.json()["seed"]["title"] == user_title
                            assert rejected.json()["seed"]["status"] == "rejected"
                    assert await memory.forget_source_event(event_id)

                listed = await client.get(route, params={"status": "stale"})
                assert listed.status_code == 200
                assert listed.json()["total"] == len(seeds)
                assert {item["seed_id"] for item in listed.json()["items"]} == set(seeds)
                assert all(item["status"] == "stale" for item in listed.json()["items"])
                assert private not in listed.text
                assert all(item["title"] is None and item["display_tags"] == [] for item in listed.json()["items"])
                assert (await memory.l2.get_experience_seed(seed_id=seeds[1]))["title"] == user_title

                for action, expected_status in (("promote", 409), ("reject", 404)):
                    response = await client.post(f"{route}/{seeds[0]}/{action}")
                    assert response.status_code == expected_status
                    assert private not in response.text
                assert not await memory.l2.update_experience_seed(seed_id=seeds[0], status="rejected")
                assert (await memory.l2.get_experience_seed(seed_id=seeds[0]))["status"] == "stale"
                assert (await client.get(route, params={"status": "rejected"})).json()["total"] == 0
    finally:
        await memory.shutdown()


@pytest.mark.parametrize("bounds", [{}, {"time_start": 100.0, "time_end": 500.0}])
def test_organize_route_forwards_query_and_optional_time_bounds(
    public_app_with_mock_memory, bounds
):
    app, build_patcher = public_app_with_mock_memory
    unified = MemoryApiStub(l1=object(), l2=MagicMock(spec=[]))

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.organize_experience_draft",
            new=AsyncMock(
                return_value={
                    "status": "draft",
                    "draft": {
                        "draft_id": "draft-japan",
                        "status": "editing",
                        "query_text": "2026年5月1日到10日 日本旅行",
                        "title": "日本旅行",
                        "one_sentence_review": "从东京到京都的一段旅行。",
                        "time_start": 100.0,
                        "time_end": 500.0,
                        "chapters": [],
                        "possible_evidence": [],
                        "excluded_evidence": [],
                        "created_experience_id": None,
                        "created_at": 1.0,
                        "updated_at": 1.0,
                    },
                    "choices": [],
                    "message": None,
                }
            ),
        ) as organize,
    ):
        response = TestClient(app).post(
            "/api/memory/l2/experience-drafts/organize",
            json={"query_text": "2026年5月1日到10日 日本旅行", **bounds},
        )

    assert response.status_code == 200
    assert response.json()["draft"]["draft_id"] == "draft-japan"
    organize.assert_awaited_once_with(
        unified,
        query_text="2026年5月1日到10日 日本旅行",
        time_start=bounds.get("time_start"),
        time_end=bounds.get("time_end"),
    )


def test_get_experience_draft_projects_distinct_counts_without_writes(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    stored_draft = {
        "draft_id": "draft-japan",
        "status": "editing",
        "title": "日本旅行",
        "updated_at": 10.0,
        "chapters": [
            {
                "chapter_id": "chapter-route",
                "episode_ids": ["ep-shared", "ep-train"],
                "event_ids": ["evt-direct", "evt-shared"],
            },
            {
                "chapter_id": "chapter-lodging",
                "episode_ids": ["ep-shared", "ep-lodging"],
                "event_ids": [],
            },
        ],
        "possible_evidence": [
            {
                "ref_type": "episode",
                "ref_id": "ep-possible",
                "title": "可能相关",
                "summary": "另一段来源片段。",
            }
        ],
        "excluded_evidence": [
            {
                "ref_type": "event",
                "ref_id": "evt-excluded",
                "title": "已排除事件",
                "summary": "不属于这段经历。",
            }
        ],
    }
    l2.get_experience_draft = AsyncMock(side_effect=lambda **_: copy.deepcopy(stored_draft))

    async def update_experience_draft(**updates):
        assert updates["expected_updated_at"] == 10.0
        stored_draft.update(
            copy.deepcopy(
                {
                    key: value
                    for key, value in updates.items()
                    if key not in {"draft_id", "expected_updated_at"}
                }
            )
        )
        return True

    l2.update_experience_draft = AsyncMock(side_effect=update_experience_draft)
    active_fetches = 0
    max_active_fetches = 0

    async def list_episode_events(*, episode_id: str, limit: int):
        nonlocal active_fetches, max_active_fetches
        assert limit == 10_000
        active_fetches += 1
        max_active_fetches = max(max_active_fetches, active_fetches)
        await asyncio.sleep(0.01)
        active_fetches -= 1
        memberships = {
            "ep-shared": [
                {"event_id": "evt-shared"},
                {"event_id": "evt-shared"},
            ],
            "ep-train": [
                {"event_id": "evt-train"},
            ],
            "ep-lodging": [
                {"event_id": "evt-lodging"},
            ],
            "ep-possible": [
                {"event_id": "evt-possible"},
                {"event_id": "evt-possible"},
            ],
        }
        return memberships[episode_id]

    l2.list_episode_events = AsyncMock(side_effect=list_episode_events)
    unified = MemoryApiStub(l2=l2)

    with build_patcher(unified):
        first_response = TestClient(app).get(
            "/api/memory/l2/experience-drafts/draft-japan",
        )
        second_response = TestClient(app).get(
            "/api/memory/l2/experience-drafts/draft-japan",
        )

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    payload = first_response.json()
    assert payload["chapters"][0]["event_count"] == 3
    assert payload["chapters"][1]["event_count"] == 2
    assert payload["possible_evidence"][0]["event_count"] == 1
    assert payload["excluded_evidence"][0]["event_count"] == 1
    assert second_response.json() == payload
    assert max_active_fetches > 1
    fetched_episode_ids = [
        call.kwargs["episode_id"] for call in l2.list_episode_events.await_args_list
    ]
    assert sorted(fetched_episode_ids) == sorted(
        [
            "ep-shared",
            "ep-train",
            "ep-lodging",
            "ep-possible",
        ] * 2
    )
    l2.update_experience_draft.assert_not_awaited()
    assert payload["updated_at"] == 10.0


def test_get_experience_draft_keeps_episode_counts_unknown_without_membership_capability(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    draft = {
        "draft_id": "draft-unknown",
        "status": "editing",
        "title": "Unknown membership",
        "updated_at": 3.0,
        "chapters": [
            {
                "chapter_id": "chapter-episode",
                "episode_ids": ["ep-unknown"],
                "event_ids": ["evt-direct"],
            }
        ],
        "possible_evidence": [
            {
                "ref_type": "event",
                "ref_id": "evt-possible",
                "title": "Direct event",
                "summary": "Explicit evidence.",
            }
        ],
        "excluded_evidence": [
            {
                "ref_type": "unsupported",
                "ref_id": "unknown-ref",
                "title": "Unknown evidence",
                "summary": "No count capability exists.",
            }
        ],
    }
    l2 = MagicMock(spec=[])
    l2.get_experience_draft = AsyncMock(return_value=copy.deepcopy(draft))
    l2.update_experience_draft = AsyncMock(return_value=True)

    with build_patcher(MemoryApiStub(l2=l2)):
        response = TestClient(app).get(
            "/api/memory/l2/experience-drafts/draft-unknown",
        )

    assert response.status_code == 200
    payload = response.json()
    assert "event_count" not in payload["chapters"][0]
    assert payload["possible_evidence"][0]["event_count"] == 1
    assert "event_count" not in payload["excluded_evidence"][0]
    l2.update_experience_draft.assert_not_awaited()


def test_get_experience_draft_bounds_membership_read_concurrency(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    episode_ids = [f"ep-{index}" for index in range(30)]
    draft = {
        "draft_id": "draft-large",
        "status": "editing",
        "title": "Large draft",
        "updated_at": 7.0,
        "chapters": [
            {
                "chapter_id": "chapter-large",
                "episode_ids": episode_ids,
                "event_ids": [],
            }
        ],
        "possible_evidence": [],
        "excluded_evidence": [],
    }
    active_reads = 0
    max_active_reads = 0

    async def list_episode_events(*, episode_id: str, limit: int):
        nonlocal active_reads, max_active_reads
        active_reads += 1
        max_active_reads = max(max_active_reads, active_reads)
        await asyncio.sleep(0.01)
        active_reads -= 1
        return [{"event_id": f"evt-{episode_id}"}]

    l2 = MagicMock(spec=[])
    l2.get_experience_draft = AsyncMock(return_value=copy.deepcopy(draft))
    l2.list_episode_events = AsyncMock(side_effect=list_episode_events)
    l2.update_experience_draft = AsyncMock(return_value=True)

    with build_patcher(MemoryApiStub(l2=l2)):
        response = TestClient(app).get(
            "/api/memory/l2/experience-drafts/draft-large",
        )

    assert response.status_code == 200
    assert response.json()["chapters"][0]["event_count"] == 30
    assert 1 < max_active_reads <= 8


def test_public_draft_mutations_require_versions_and_report_conflicts(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience_draft = AsyncMock(return_value={"draft_id": "draft-cas", "status": "editing", "updated_at": 2.0})
    l2.edit_experience_draft = AsyncMock(return_value=None)
    with build_patcher(MemoryApiStub(l2=l2)):
        client = TestClient(app)
        url = "/api/memory/l2/experience-drafts/draft-cas"
        assert client.patch(url, json={"title": "Missing version"}).status_code == 428
        assert client.post(url + "/create").status_code == 428
        assert client.post(url + "/cover", files={"file": ("cover.jpg", b"image", "image/jpeg")}).status_code == 428
        assert client.patch(url, json={"title": "Stale draft", "expected_updated_at": 1.0}).status_code == 409
    l2.edit_experience_draft.assert_awaited_once_with(draft_id="draft-cas", title="Stale draft", expected_updated_at=1.0)


def test_update_experience_draft_autosaves_editable_fields(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience_draft = AsyncMock(return_value={"draft_id": "draft-japan", "status": "editing", "title": "Original", "updated_at": 1.0})
    receipt = {"draft_id": "draft-japan", "status": "editing", "title": "Edited", "updated_at": 2.0}
    l2.edit_experience_draft = AsyncMock(return_value=receipt)
    with build_patcher(MemoryApiStub(l2=l2)):
        response = TestClient(app).patch("/api/memory/l2/experience-drafts/draft-japan", json={"title": "Edited", "expected_updated_at": 1.0})
    assert response.status_code == 200
    assert response.json() == receipt
    l2.edit_experience_draft.assert_awaited_once_with(draft_id="draft-japan", title="Edited", expected_updated_at=1.0)
    l2.get_experience_draft.assert_awaited_once()


@pytest.mark.asyncio
async def test_public_draft_cover_and_promotion_persist_with_idempotent_retry(
    public_app_with_mock_memory, tmp_path, monkeypatch
):
    import base64
    from httpx import ASGITransport, AsyncClient
    from _shared.memory_schema import apply_memory_shared_schema
    from magi.memory.l2.store import L2CognitionStore
    from magi.memory.manual_entries.asset_store import ManualEntryAssetStore

    app, build_patcher = public_app_with_mock_memory
    db_path = str(tmp_path / "memory.db")
    await apply_memory_shared_schema(db_path)
    l2 = L2CognitionStore(db_path=db_path)
    await l2.initialize()
    await l2.create_episode(
        episode_id="ep-trip", status="active", label="Train trip", time_start=100.0, time_end=200.0
    )
    await l2.create_experience_draft(
        draft_id="draft-trip",
        query_text="Trip",
        title="Japan trip",
        one_sentence_review="A train trip.",
        time_start=100.0,
        time_end=200.0,
        chapters=[
            {"chapter_id": "train", "title": "Train", "episode_ids": ["ep-trip"], "event_ids": []}
        ],
        possible_evidence=[],
    )
    original = await l2.get_experience_draft(draft_id="draft-trip")
    assets = ManualEntryAssetStore(media_root=tmp_path / "media")
    monkeypatch.setattr(
        "magi.api.routers.memory.dependencies._resolve_manual_entry_asset_store",
        lambda: assets,
    )
    image = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aXn8AAAAASUVORK5CYII="
    )
    with build_patcher(MemoryApiStub(l2=l2, l1=None, l3=None)):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            listing = await client.get(
                "/api/memory/l2/experience-drafts",
                params={"status": "editing", "limit": 3, "offset": 0},
            )
            assert listing.status_code == 200
            assert listing.json() == {"items": [original], "total": 1, "limit": 3, "offset": 0}
            uploaded = await client.post(
                "/api/memory/l2/experience-drafts/draft-trip/cover",
                params={"expected_updated_at": original["updated_at"]},
                files={"file": ("cover.png", image, "image/png")},
            )
            assert uploaded.status_code == 200
            saved = await l2.get_experience_draft(draft_id="draft-trip")
            asset_ref = uploaded.json()["user_cover_asset_ref"]
            assert saved["user_cover_asset_ref"] == asset_ref
            assert assets.resolve(asset_ref) == (image, "image/png")
            assert uploaded.json()["updated_at"] == saved["updated_at"] > original["updated_at"]
            params = {"expected_updated_at": saved["updated_at"]}
            first = await client.post(
                "/api/memory/l2/experience-drafts/draft-trip/create", params=params
            )
            assert first.status_code == 200
            experience_id = first.json()["experience_id"]
            assert first.json()["experience"]["user_cover_asset_ref"] == asset_ref
            assert first.json()["experience"]["title"] == "Japan trip"
            await l2.update_experience(
                experience_id=experience_id, user_note="Added after creation"
            )
            retry = await client.post(
                "/api/memory/l2/experience-drafts/draft-trip/create", params=params
            )
            assert retry.status_code == 200
            assert retry.json()["experience_id"] == experience_id
            assert retry.json()["experience"]["user_note"] == "Added after creation"
            assert [row["experience_id"] for row in await l2.list_experiences()] == [experience_id]
            assert [
                (row["member_type"], row["member_id"])
                for row in await l2.list_experience_members(experience_id=experience_id)
            ] == [("episode", "ep-trip")]
            completed = await l2.get_experience_draft(draft_id="draft-trip")
            assert (completed["status"], completed["created_experience_id"]) == (
                "completed",
                experience_id,
            )
            assert (
                await client.get("/api/memory/l2/experience-drafts", params={"status": "editing"})
            ).json()["items"] == []
    files = [path for path in (tmp_path / "media").rglob("*") if path.is_file()]
    assert len(files) == 1
    assert files[0].read_bytes() == image


def test_create_experience_seed_from_episode_ids_can_promote(public_app_with_mock_memory):
    from magi.memory.l2.experiences.models import ExperiencePromotionStats

    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_episode = AsyncMock(
        side_effect=lambda *, episode_id: {"episode_id": episode_id, "status": "active"}
    )
    l2.add_experience_seed_evidence = AsyncMock(return_value=1)
    l2.get_experience_seed = AsyncMock(
        return_value={
            "seed_id": "seed1",
            "seed_type": "manual",
            "status": "promoted",
            "title": "Japan trip planning",
        }
    )
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Japan trip planning",
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_experience_members = AsyncMock(return_value=[])
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(return_value=None)
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = None
    unified.scenario_llm_pool = object()

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.discover_manual_experience_seed",
            new=AsyncMock(return_value="seed1"),
        ) as discover_seed,
        patch(
            "magi.memory.l2.experiences.application.promote_experiences_from_episodes",
            new=AsyncMock(
                return_value=ExperiencePromotionStats(promoted=1, promoted_experience_ids=["exp1"])
            ),
        ) as promote,
    ):
        client = TestClient(app)
        response = client.post(
            "/api/memory/l2/experience-seeds",
            json={
                "episode_ids": ["ep1", "ep2"],
                "title_hint": "Japan trip planning",
                "promote_now": True,
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["seed_id"] == "seed1"
    assert body["promoted_experience_id"] == "exp1"
    assert body["experience"]["experience_id"] == "exp1"
    discover_seed.assert_awaited_once_with(
        l2,
        episode_id="ep1",
        title="Japan trip planning",
    )
    l2.add_experience_seed_evidence.assert_awaited_once()
    assert l2.add_experience_seed_evidence.await_args.kwargs["evidence"][0]["ref_id"] == "ep2"
    promote.assert_awaited_once()
    assert promote.await_args.args == (l2,)
    assert promote.await_args.kwargs["target_seed_id"] == "seed1"
    assert "selector" not in promote.await_args.kwargs


def test_create_experience_seed_from_event_ids_resolves_episode(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.find_episode_for_event = AsyncMock(return_value={"episode_id": "ep-from-event"})
    l2.get_episode = AsyncMock(return_value={"episode_id": "ep-from-event", "status": "active"})
    l2.add_experience_seed_evidence = AsyncMock(return_value=0)
    l2.get_experience_seed = AsyncMock(
        return_value={
            "seed_id": "seed-event",
            "seed_type": "manual",
            "status": "accepted",
            "title": "Found from event",
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None
    unified.l1 = MagicMock(spec=[])
    unified.l1.fetch_events = AsyncMock(
        return_value=[{"event_id": "evt1", "content": "Selected event"}]
    )

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.discover_manual_experience_seed",
            new=AsyncMock(return_value="seed-event"),
        ) as discover_seed,
    ):
        client = TestClient(app)
        response = client.post(
            "/api/memory/l2/experience-seeds",
            json={
                "event_ids": ["evt1"],
                "title_hint": "Found from event",
                "promote_now": False,
            },
        )

    assert response.status_code == 200
    assert response.json()["seed_id"] == "seed-event"
    l2.find_episode_for_event.assert_awaited_once_with(event_id="evt1")
    discover_seed.assert_awaited_once_with(
        l2,
        episode_id="ep-from-event",
        title="Found from event",
    )


def test_create_experience_seed_rejects_invalidated_episode(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_episode = AsyncMock(
        return_value={
            "episode_id": "ep-private",
            "status": "invalidated",
            "summary": "Private generated summary",
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None
    unified.l1 = None

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.discover_manual_experience_seed",
            new=AsyncMock(),
        ) as discover_seed,
    ):
        response = TestClient(app).post(
            "/api/memory/l2/experience-seeds",
            json={"episode_ids": ["ep-private"]},
        )

    assert response.status_code == 409
    assert "Private generated summary" not in response.text
    discover_seed.assert_not_awaited()


def test_list_experience_seeds_returns_readable_candidates(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.list_experience_seeds = AsyncMock(
        return_value=[
            {
                "seed_id": "seed1",
                "seed_type": "project",
                "status": "candidate",
                "title": "",
                "description": "",
                "anchor_entity_ids": ["software:github"],
                "anchor_place_ids": [],
                "anchor_topic_keys": ["topic:pull-request"],
                "time_start": 1,
                "time_end": 2,
                "confidence": 0.7,
                "created_by": "system",
            }
        ]
    )
    l2.list_experience_seed_evidence = AsyncMock(
        return_value=[
            {"ref_type": "episode", "ref_id": "ep1", "role": "trigger"},
            {"ref_type": "episode", "ref_id": "ep2", "role": "support"},
        ]
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None

    with build_patcher(unified):
        client = TestClient(app)
        response = client.get("/api/memory/l2/experience-seeds")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["seed_id"] == "seed1"
    assert item["display_title"] == "可能是围绕 github、pull request 的经历"
    assert item["display_tags"] == ["github", "pull request"]
    assert item["evidence_count"] == 2
    l2.list_experience_seeds.assert_awaited_once_with(
        status="candidate",
        limit=None,
    )


def test_promote_experience_seed_targets_selected_seed(public_app_with_mock_memory):
    from magi.memory.l2.experiences.models import ExperiencePromotionStats

    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience_seed = AsyncMock(
        side_effect=[
            {
                "seed_id": "seed1",
                "status": "candidate",
                "title": "Japan planning",
            },
            {
                "seed_id": "seed1",
                "status": "promoted",
                "title": "Japan planning",
                "promoted_experience_id": "exp1",
            },
        ]
    )
    l2.update_experience_seed = AsyncMock(return_value=True)
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Japan planning",
            "time_start": 1,
            "time_end": 2,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_experience_members = AsyncMock(return_value=[])
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(return_value=None)
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = None
    unified.scenario_llm_pool = object()

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.promote_experiences_from_episodes",
            new=AsyncMock(
                return_value=ExperiencePromotionStats(promoted=1, promoted_experience_ids=["exp1"])
            ),
        ) as promote,
    ):
        client = TestClient(app)
        response = client.post("/api/memory/l2/experience-seeds/seed1/promote")

    assert response.status_code == 200
    assert response.json()["promoted_experience_id"] == "exp1"
    l2.update_experience_seed.assert_awaited_once_with(
        seed_id="seed1",
        expected_statuses=["candidate"],
        status="accepted",
    )
    promote.assert_awaited_once()
    assert promote.await_args.args == (l2,)
    assert promote.await_args.kwargs["target_seed_id"] == "seed1"
    assert "selector" not in promote.await_args.kwargs


@pytest.mark.parametrize("seed_status", ["stale", "rejected", "invalidated"])
def test_promote_experience_seed_rejects_inactive_seed(
    public_app_with_mock_memory,
    seed_status,
):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience_seed = AsyncMock(
        return_value={
            "seed_id": "seed1",
            "status": seed_status,
            "title": "Private stale seed",
            "promoted_experience_id": None,
        }
    )
    l2.update_experience_seed = AsyncMock(return_value=True)
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.promote_experiences_from_episodes",
            new=AsyncMock(),
        ) as promote,
    ):
        response = TestClient(app).post("/api/memory/l2/experience-seeds/seed1/promote")

    assert response.status_code == 409
    l2.update_experience_seed.assert_not_awaited()
    promote.assert_not_awaited()


def test_promote_experience_seed_hides_invalidated_linked_experience(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience_seed = AsyncMock(
        return_value={
            "seed_id": "seed1",
            "status": "stale",
            "promoted_experience_id": "exp-private",
        }
    )
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp-private",
            "status": "invalidated",
            "title": "Private invalidated experience",
        }
    )
    l2.update_experience_seed = AsyncMock(return_value=True)
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.promote_experiences_from_episodes",
            new=AsyncMock(),
        ) as promote,
    ):
        response = TestClient(app).post("/api/memory/l2/experience-seeds/seed1/promote")

    assert response.status_code == 404
    assert "Private invalidated experience" not in response.text
    l2.update_experience_seed.assert_not_awaited()
    promote.assert_not_awaited()


def test_promote_experience_seed_is_idempotent_for_active_link(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience_seed = AsyncMock(
        return_value={
            "seed_id": "seed1",
            "status": "promoted",
            "title": "Japan planning",
            "promoted_experience_id": "exp1",
        }
    )
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Japan planning",
            "time_start": 1,
            "time_end": 2,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_experience_members = AsyncMock(return_value=[])
    l2.update_experience_seed = AsyncMock(return_value=True)
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(return_value=None)
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = None

    with (
        build_patcher(unified),
        patch(
            "magi.memory.l2.experiences.application.promote_experiences_from_episodes",
            new=AsyncMock(),
        ) as promote,
    ):
        response = TestClient(app).post("/api/memory/l2/experience-seeds/seed1/promote")

    assert response.status_code == 200
    assert response.json()["promoted_experience_id"] == "exp1"
    assert response.json()["experience"]["experience_id"] == "exp1"
    l2.update_experience_seed.assert_not_awaited()
    promote.assert_not_awaited()


def test_reject_experience_seed_marks_it_rejected(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.update_experience_seed = AsyncMock(return_value=True)
    l2.get_experience_seed = AsyncMock(
        return_value={
            "seed_id": "seed1",
            "status": "rejected",
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None

    with build_patcher(unified):
        client = TestClient(app)
        response = client.post("/api/memory/l2/experience-seeds/seed1/reject")

    assert response.status_code == 200
    assert response.json()["seed"]["status"] == "rejected"
    l2.update_experience_seed.assert_awaited_once_with(seed_id="seed1", status="rejected")


def test_list_experiences_returns_active_reviews(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.list_experiences = AsyncMock(
        return_value=[
            {
                "experience_id": "exp1",
                "status": "active",
                "title": "Evaluate AI coding tools",
                "time_start": 1,
                "time_end": 2,
                "primary_entity_ids": [],
                "user_label": None,
                "user_note": None,
            }
        ]
    )
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(
        return_value={
            "summary_id": "sum1",
            "content": "Generated experience recap",
            "insight_metadata": {"label": "Generated experience title"},
            "updated_at": 10,
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3

    with build_patcher(unified):
        client = TestClient(app)
        response = client.get("/api/memory/l2/experiences")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["experience_review"]["label"] == "Generated experience title"
    assert item["display_title"] == "Generated experience title"
    assert item["display_description"] == "Generated experience recap"
    assert l2.list_experiences.await_args.kwargs["status"] == "active"


def test_list_experiences_extracts_structured_review_json(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.list_experiences = AsyncMock(
        return_value=[
            {
                "experience_id": "exp1",
                "status": "active",
                "title": "Fallback title",
                "time_start": 1,
                "time_end": 2,
                "primary_entity_ids": [],
                "user_label": None,
                "user_note": None,
            }
        ]
    )
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(
        return_value={
            "summary_id": "sum1",
            "content": json.dumps(
                {
                    "label": "调试 Tauri 与跑基准测试",
                    "content": "这段时间主要在调试本地热重载，并穿插跑基准测试。",
                    "key_topics": ["dev-tauri-hot.sh"],
                },
                ensure_ascii=False,
            ),
            "insight_metadata": {},
            "updated_at": 10,
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3

    with build_patcher(unified):
        client = TestClient(app)
        response = client.get("/api/memory/l2/experiences")

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["experience_review"]["label"] == "调试 Tauri 与跑基准测试"
    assert (
        item["experience_review"]["content"] == "这段时间主要在调试本地热重载，并穿插跑基准测试。"
    )
    assert item["display_title"] == "调试 Tauri 与跑基准测试"
    assert item["display_description"] == "这段时间主要在调试本地热重载，并穿插跑基准测试。"
    assert "key_topics" not in item["display_description"]


def test_experience_detail_omits_excluded_source_episodes(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Japan trip",
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_experience_members = AsyncMock(
        return_value=[
            {
                "experience_id": "exp1",
                "member_type": "episode",
                "member_id": "ep-core",
                "role": "core",
                "confidence": 0.8,
                "added_at": 5,
            },
            {
                "experience_id": "exp1",
                "member_type": "episode",
                "member_id": "ep-excluded",
                "role": "excluded",
                "confidence": 0.0,
                "added_at": 6,
            },
        ]
    )

    async def get_episode(*, episode_id: str):
        return {
            "episode_id": episode_id,
            "status": "active",
            "label": episode_id,
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }

    l2.get_episode = AsyncMock(side_effect=get_episode)
    l2.list_episode_events = AsyncMock(return_value=[])
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(return_value=None)
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = None

    with build_patcher(unified):
        client = TestClient(app)
        response = client.get("/api/memory/l2/experiences/exp1")

    assert response.status_code == 200
    body = response.json()
    assert [item["episode_id"] for item in body["source_episodes"]] == ["ep-core"]


def test_experience_detail_omits_invalidated_source_episode_content(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Visible experience",
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_experience_members = AsyncMock(
        return_value=[
            {
                "experience_id": "exp1",
                "member_type": "episode",
                "member_id": "ep-private",
                "role": "core",
                "confidence": 0.8,
                "added_at": 5,
            }
        ]
    )
    l2.get_episode = AsyncMock(
        return_value={
            "episode_id": "ep-private",
            "status": "invalidated",
            "label": "Deleted private episode",
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_episode_events = AsyncMock(return_value=[])
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(return_value=None)
    l3.get_episodic_summary_by_episode_id = AsyncMock(
        return_value={
            "summary_id": "sum-private",
            "content": "Deleted private summary",
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = None

    with build_patcher(unified):
        response = TestClient(app).get("/api/memory/l2/experiences/exp1")

    assert response.status_code == 200
    assert response.json()["source_episodes"] == []
    assert "Deleted private episode" not in response.text
    assert "Deleted private summary" not in response.text
    l3.get_episodic_summary_by_episode_id.assert_not_awaited()


def test_experience_detail_uses_l3_labels_for_source_episodes(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Developer maintenance",
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_experience_members = AsyncMock(
        return_value=[
            {
                "experience_id": "exp1",
                "member_type": "episode",
                "member_id": "ep1",
                "role": "core",
                "confidence": 0.8,
                "added_at": 5,
            }
        ]
    )
    l2.get_episode = AsyncMock(
        return_value={
            "episode_id": "ep1",
            "status": "active",
            "label": "",
            "summary": "",
            "time_start": 1,
            "time_end": 4,
            "primary_entity_ids": [],
            "user_label": None,
            "user_note": None,
        }
    )
    l2.list_episode_events = AsyncMock(return_value=[])
    l3 = MagicMock(spec=[])
    l3.get_episodic_summary_by_experience_id = AsyncMock(return_value=None)
    l3.get_episodic_summary_by_episode_id = AsyncMock(
        return_value={
            "summary_id": "sum1",
            "content": "Repeatedly restarted the local Tauri dev environment.",
            "insight_metadata": {"label": "调试 Tauri 热重载"},
            "updated_at": 10,
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = None

    with build_patcher(unified):
        client = TestClient(app)
        response = client.get("/api/memory/l2/experiences/exp1")

    assert response.status_code == 200
    body = response.json()
    assert body["source_episodes"][0]["display_title"] == "调试 Tauri 热重载"
    assert (
        body["source_episodes"][0]["display_description"]
        == "Repeatedly restarted the local Tauri dev environment."
    )

    assert body["experience_id"] == "exp1"
    assert [(row["episode_id"], row["membership_role"]) for row in body["source_episodes"]] == [
        ("ep1", "core")
    ]


def test_annotate_experience_updates_user_fields(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "annotation_revision": "a" * 64,
            "status": "active",
            "title": "Generated",
            "time_start": 1,
            "time_end": 2,
            "primary_entity_ids": [],
            "user_label": "My title",
            "user_note": None,
        }
    )
    l2.annotate_experience = AsyncMock(return_value={**l2.get_experience.return_value, "annotation_revision": "b" * 64})
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None

    with build_patcher(unified):
        client = TestClient(app)
        response = client.patch(
            "/api/memory/l2/experiences/exp1",
            json={"expected_revision": "a" * 64, "user_label": "My title", "user_pinned": True},
        )

    assert response.status_code == 200
    l2.annotate_experience.assert_awaited_once_with(
        experience_id="exp1",
        expected_revision="a" * 64,
        user_label="My title",
        user_pinned=True,
    )
    assert response.json()["display_title"] == "My title"


    assert response.json()["annotation_revision"] == "b" * 64
    l2.get_experience.assert_awaited_once()
    with build_patcher(unified):
        assert TestClient(app).patch("/api/memory/l2/experiences/exp1", json={"user_label": "No version"}).status_code == 428
        assert TestClient(app).patch("/api/memory/l2/experiences/exp1", json={"user_label": "Stale", "expected_revision": "old"}).status_code == 409
    l2.annotate_experience.assert_awaited_once()


def test_experience_cover_checks_the_original_revision_before_and_after_upload(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    current = {"experience_id": "exp1", "status": "active", "annotation_revision": "a" * 64}
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(return_value=current)
    l2.annotate_experience = AsyncMock(return_value=None)
    unified = MemoryApiStub(l2=l2)
    upload = AsyncMock(return_value={"asset_ref": "new-cover"})
    with build_patcher(unified), patch("magi.api.routers.memory.dependencies._resolve_manual_entry_asset_store", return_value=object()), patch("magi.api.routers.memory.l2.experiences_routes.store_uploaded_image_asset", upload):
        client = TestClient(app)
        assert client.post("/api/memory/l2/experiences/exp1/cover", files={"file": ("cover.png", b"image")}).status_code == 428
        assert client.post("/api/memory/l2/experiences/exp1/cover", data={"expected_revision": "old"}, files={"file": ("cover.png", b"image")}).status_code == 409
        upload.assert_not_awaited()
        assert client.post("/api/memory/l2/experiences/exp1/cover", data={"expected_revision": "a" * 64}, files={"file": ("cover.png", b"image")}).status_code == 409
        upload.assert_awaited_once()
        l2.annotate_experience.assert_awaited_once_with(experience_id="exp1", expected_revision="a" * 64, user_cover_asset_ref="new-cover")


def test_hide_experience_sets_hidden_status(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.update_experience = AsyncMock(return_value=True)
    active = {
        "experience_id": "exp1",
        "status": "active",
        "title": "Generated",
        "time_start": 1,
        "time_end": 2,
        "primary_entity_ids": [],
    }
    hidden = {
        "experience_id": "exp1",
        "status": "hidden",
        "title": "Generated",
        "time_start": 1,
        "time_end": 2,
        "primary_entity_ids": [],
    }
    l2.get_experience = AsyncMock(side_effect=[active, hidden])
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = None

    with build_patcher(unified):
        client = TestClient(app)
        response = client.post("/api/memory/l2/experiences/exp1/hide")

    assert response.status_code == 200
    l2.update_experience.assert_awaited_once_with(
        experience_id="exp1",
        expected_status="active",
        status="hidden",
    )
    assert response.json()["status"] == "hidden"


def test_hide_invalidated_experience_does_not_restore_it(public_app_with_mock_memory):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp-private",
            "status": "invalidated",
            "title": "Deleted private experience",
        }
    )
    l2.update_experience = AsyncMock(return_value=True)
    unified = MemoryApiStub(l2=l2, l3=None)

    with build_patcher(unified):
        response = TestClient(app).post("/api/memory/l2/experiences/exp-private/hide")

    assert response.status_code == 404
    assert "Deleted private experience" not in response.text
    l2.update_experience.assert_not_awaited()


def test_regenerate_route_passes_exact_experience_and_members_to_generator(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(
        return_value={
            "experience_id": "exp1",
            "status": "active",
            "title": "Evaluate tools",
            "time_start": 1,
            "time_end": 2,
            "primary_entity_ids": [],
        }
    )
    l2.list_experience_members = AsyncMock(
        return_value=[
            {"member_type": "episode", "member_id": "ep1", "role": "core", "confidence": 0.8}
        ]
    )
    l2.get_episode = AsyncMock(return_value={"episode_id": "ep1", "label": "Read docs"})
    l2.list_episode_events = AsyncMock(return_value=[{"event_id": "e1"}])
    l2.update_experience = AsyncMock(return_value=True)
    l3 = MagicMock(spec=[])
    l3.generate_experience_summary = AsyncMock(
        return_value={
            "summary_id": "sum1",
            "content": "Generated experience recap",
            "insight_metadata": {
                "source_experience_id": "exp1",
                "label": "Generated title",
            },
            "updated_at": 5,
        }
    )
    unified = MemoryApiStub()
    unified.l2 = l2
    unified.l3 = l3
    unified.l1 = MagicMock(spec=[])

    with build_patcher(unified):
        client = TestClient(app)
        response = client.post("/api/memory/l2/experiences/exp1/regenerate")

    assert response.status_code == 200
    l3.generate_experience_summary.assert_awaited_once_with(
        l1_store=unified.l1,
        l2_store=l2,
        experience=l2.get_experience.return_value,
        experience_members=[
            {"member_type": "episode", "member_id": "ep1", "role": "core", "confidence": 0.8}
        ],
    )
    l2.update_experience.assert_awaited_once_with(
        experience_id="exp1",
        expected_status="active",
        title="Generated title",
        magi_interpretation="Generated experience recap",
    )
    assert response.json()["experience_review"]["label"] == "Generated title"
    assert response.json()["experience_review"]["content"] == "Generated experience recap"


def test_regenerate_experience_does_not_return_content_deleted_during_generation(
    public_app_with_mock_memory,
):
    app, build_patcher = public_app_with_mock_memory
    active = {
        "experience_id": "exp-private-race",
        "status": "active",
        "title": "Private experience",
        "time_start": 1,
        "time_end": 2,
        "primary_entity_ids": [],
    }
    invalidated = {**active, "status": "invalidated"}
    l2 = MagicMock(spec=[])
    l2.get_experience = AsyncMock(side_effect=[active, invalidated])
    l2.list_experience_members = AsyncMock(return_value=[])
    l2.update_experience = AsyncMock(return_value=True)
    l3 = MagicMock(spec=[])
    l3.generate_experience_summary = AsyncMock(
        return_value={
            "summary_id": "sum-private-race",
            "content": "Deleted private recap",
            "insight_metadata": {"label": "Deleted private title"},
        }
    )
    unified = MemoryApiStub(l1=MagicMock(spec=[]), l2=l2, l3=l3)

    with build_patcher(unified):
        response = TestClient(app).post("/api/memory/l2/experiences/exp-private-race/regenerate")

    assert response.status_code == 404
    assert "Deleted private" not in response.text
    l2.update_experience.assert_not_awaited()
