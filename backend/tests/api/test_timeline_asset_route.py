"""Tests for the timeline asset serving (GET /api/timeline/asset/{ref:path})."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers.timeline import timeline_router
from magi.memory.manual_entries.models import ManualEntry
from magi.memory.manual_entries.asset_store import ManualEntryAssetStore
from magi.memory.manual_entries.store import ManualEntryStore
from _shared.timeline import build_timeline_service
from magi.timeline.persistence.sqlite_cover import SqliteTimelineCoverRepository
from _shared.memory_schema import apply_memory_shared_schema


async def _delete_manual_entry(store: ManualEntryStore, entry_id: str) -> None:
    assert await store.request_delete(entry_id, requested_at=time.time())
    assert await store.finalize_delete(entry_id, deleted_at=time.time())


@pytest.mark.parametrize(
    "asset_ref",
    [
        pytest.param("", id="serve_asset_returns_none_for_empty_ref"),
        pytest.param("unknown://nope.jpg", id="serve_asset_returns_none_for_unknown_scheme"),
    ],
)
@pytest.mark.asyncio
async def test_serve_asset_ignores_unsupported_ref(unified_memory_for_tests, asset_ref):
    service = build_timeline_service(unified_memory_for_tests)
    result = await service.serve_asset(asset_ref=asset_ref)
    assert result is None


@pytest.mark.asyncio
async def test_old_path_and_source_local_ids_never_read_host_files(tmp_path):
    from unittest.mock import AsyncMock

    file = tmp_path / "private.png"
    file.write_bytes(b"private")
    memory = SimpleNamespace(l1=SimpleNamespace(query_events=AsyncMock()))
    provider = SimpleNamespace(read=AsyncMock())
    service = build_timeline_service(memory, source_objects=provider)
    for ref in (f"file://{file}", f"photo-library://{file}", "source-object://apple-photos:UUID"):
        assert await service.serve_asset(asset_ref=ref) is None
    provider.read.assert_not_awaited()
    memory.l1.query_events.assert_not_awaited()


@pytest.mark.asyncio
async def test_serve_asset_requires_a_live_reference(unified_memory_for_tests, tmp_path):
    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    asset_ref = asset_store.store_bytes(b"shared-bytes", content_type="image/png")
    entry_store = ManualEntryStore(db_path=unified_memory_for_tests.memory_db_path)
    for entry_id in ("entry-deleted", "entry-shared"):
        await entry_store.create(
            ManualEntry(
                entry_id=entry_id,
                created_at=time.time(),
                event_at=time.time(),
                body=entry_id,
                attachments=[asset_ref],
            )
        )

    service = build_timeline_service(
        unified_memory_for_tests,
        manual_entry_asset_store=asset_store,
    )
    await _delete_manual_entry(entry_store, "entry-deleted")
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) == (
        b"shared-bytes",
        "image/png",
    )

    await _delete_manual_entry(entry_store, "entry-shared")
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) is None


@pytest.mark.asyncio
async def test_serve_asset_rejects_a_delete_gated_manual_entry(
    unified_memory_for_tests,
    tmp_path,
):
    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    asset_ref = asset_store.store_bytes(b"private-bytes", content_type="image/png")
    entry_store = ManualEntryStore(db_path=unified_memory_for_tests.memory_db_path)
    await entry_store.create(
        ManualEntry(
            entry_id="entry-delete-gated",
            created_at=time.time(),
            event_at=time.time(),
            body="private",
            attachments=[asset_ref],
        )
    )
    service = build_timeline_service(
        unified_memory_for_tests,
        manual_entry_asset_store=asset_store,
    )
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) == (
        b"private-bytes",
        "image/png",
    )

    assert await entry_store.request_delete(
        "entry-delete-gated",
        requested_at=time.time(),
    )

    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) is None


@pytest.mark.asyncio
async def test_serve_asset_rejects_an_incomplete_manual_entry_replacement(
    unified_memory_for_tests,
    tmp_path,
):
    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    old_asset_ref = asset_store.store_bytes(b"old-bytes", content_type="image/png")
    new_asset_ref = asset_store.store_bytes(b"new-bytes", content_type="image/png")
    entry_store = ManualEntryStore(db_path=unified_memory_for_tests.memory_db_path)
    entry = ManualEntry(
        entry_id="entry-replacement-pending",
        created_at=time.time(),
        event_at=time.time(),
        body="before",
        attachments=[old_asset_ref],
        l1_event_id="event-old",
    )
    await entry_store.create(entry)
    service = build_timeline_service(
        unified_memory_for_tests,
        manual_entry_asset_store=asset_store,
    )
    assert await service.serve_asset(client_id="local-owner", asset_ref=old_asset_ref) == (
        b"old-bytes",
        "image/png",
    )

    entry.body = "after"
    entry.attachments = [new_asset_ref]
    assert await entry_store.replace_and_reserve_l1_projection(
        entry,
        "event-new",
        expected_previous_event_id="event-old",
    )

    assert await service.serve_asset(client_id="local-owner", asset_ref=old_asset_ref) is None
    assert await service.serve_asset(client_id="local-owner", asset_ref=new_asset_ref) is None


@pytest.mark.asyncio
async def test_serve_asset_rejects_unowned_covers_and_honors_visible_period_owners(
    unified_memory_for_tests,
    tmp_path,
):
    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    asset_ref = asset_store.store_bytes(b"cover-owner", content_type="image/webp")
    service = build_timeline_service(
        unified_memory_for_tests,
        manual_entry_asset_store=asset_store,
    )
    db_path = unified_memory_for_tests.memory_db_path

    with sqlite3.connect(db_path) as db:
        db.execute(
            """
            INSERT INTO experiences(
                experience_id, status, time_start, time_end,
                user_cover_asset_ref, created_at, updated_at
            ) VALUES ('experience-cover', 'active', 1, 2, ?, 1, 1)
            """,
            (asset_ref,),
        )
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) is None

    with sqlite3.connect(db_path) as db:
        db.execute(
            "UPDATE experiences SET status = 'invalidated' WHERE experience_id = 'experience-cover'"
        )
        db.execute(
            """
            INSERT INTO experience_drafts(
                draft_id, status, query_text, title, one_sentence_review,
                time_start, time_end, user_cover_asset_ref, created_at, updated_at
            ) VALUES ('draft-cover', 'editing', '', '', '', 1, 2, ?, 1, 1)
            """,
            (asset_ref,),
        )
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) is None

    with sqlite3.connect(db_path) as db:
        db.execute("DELETE FROM experience_drafts WHERE draft_id = 'draft-cover'")
    cover_store = SqliteTimelineCoverRepository(db_path=db_path)
    await cover_store.set_preference(
        scale="month",
        period_start=1,
        period_end=2,
        mode="asset",
        asset_ref=asset_ref,
    )
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) == (
        b"cover-owner",
        "image/webp",
    )

    await cover_store.clear_preference(scale="month", period_start=1, period_end=2)
    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) is None


@pytest.mark.asyncio
async def test_serve_asset_ignores_legacy_cover_with_unknown_source(
    unified_memory_for_tests,
    tmp_path,
):
    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    asset_ref = asset_store.store_bytes(b"private upload", content_type="image/png")
    db_path = unified_memory_for_tests.memory_db_path
    with sqlite3.connect(db_path) as db:
        db.execute(
            """
            INSERT INTO timeline_cover_preferences(
                scope_key, scale, period_start, period_end, mode,
                asset_ref, source, updated_at
            ) VALUES ('day:1:2', 'day', 1, 2, 'asset', ?, 'untrusted', 1)
            """,
            (asset_ref,),
        )

    service = build_timeline_service(
        unified_memory_for_tests,
        manual_entry_asset_store=asset_store,
    )

    assert await service.serve_asset(client_id="local-owner", asset_ref=asset_ref) is None


def test_public_timeline_asset_route_streams_manual_entry_asset(
    tmp_path,
    monkeypatch,
):
    memory_db_path = tmp_path / "memory.db"
    asyncio.run(apply_memory_shared_schema(str(memory_db_path)))
    asset_store = ManualEntryAssetStore(media_root=tmp_path / "media")
    photo = BytesIO()
    Image.new("RGBA", (800, 1600), (10, 20, 30, 70)).save(photo, format="PNG")
    asset_ref = asset_store.store_bytes(photo.getvalue(), content_type="image/png")
    entry_store = ManualEntryStore(db_path=str(memory_db_path))
    asyncio.run(
        entry_store.create(
            ManualEntry(
                entry_id="entry-route-asset",
                created_at=time.time(),
                event_at=time.time(),
                body="route asset",
                attachments=[asset_ref],
            )
        )
    )
    app = FastAPI()
    app.include_router(
        _build_public_router(timeline_router, _PUBLIC_ROUTE_METHODS["timeline"]),
        prefix="/api/timeline",
    )

    monkeypatch.setattr(
        "magi.api.routers.timeline.get_api_runtime_dependencies",
        lambda: SimpleNamespace(timeline_service=build_timeline_service(
            SimpleNamespace(memory_db_path=str(memory_db_path)), manual_entry_asset_store=asset_store,
        )),
    )

    client = TestClient(app, headers={"x-magi-client-id": "local-owner"})
    response = client.get(f"/api/timeline/asset/{quote(asset_ref, safe='')}")

    assert response.status_code == 200
    assert response.content == photo.getvalue()
    assert response.headers["content-type"] == "image/png"

    preview = f"/api/timeline/asset/{quote('thumbnail://640/' + asset_ref, safe='')}"
    small = client.get(preview)
    assert small.status_code == 200 and small.headers["content-type"] == "image/png"
    assert small.headers["cache-control"] == "private, no-store"
    with Image.open(BytesIO(small.content)) as rendered:
        assert rendered.size == (320, 640) and rendered.getpixel((0, 0))[-1] == 70

    banner = f"/api/timeline/asset/{quote('thumbnail://1280/' + asset_ref, safe='')}"
    large = client.get(banner)
    assert large.headers["cache-control"] == "private, no-store"
    with Image.open(BytesIO(large.content)) as rendered:
        assert rendered.size == (640, 1280)

    assert asyncio.run(
        entry_store.request_delete(
            "entry-route-asset",
            requested_at=time.time(),
        )
    )
    hidden = client.get(f"/api/timeline/asset/{quote(asset_ref, safe='')}")
    assert hidden.status_code == 404
    assert client.get(preview).status_code == 404
    assert client.get(banner).status_code == 404
    assert asyncio.run(
        entry_store.finalize_delete(
            "entry-route-asset",
            deleted_at=time.time(),
        )
    )

    outside = tmp_path / "private.jpg"
    outside.write_bytes(b"private-file")
    forged_ref = f"manual-entry-asset://{outside}"
    asyncio.run(
        entry_store.create(
            ManualEntry(
                entry_id="entry-forged-asset",
                created_at=time.time(),
                event_at=time.time(),
                body="forged asset",
                attachments=[forged_ref],
            )
        )
    )

    forged = client.get(f"/api/timeline/asset/{quote(forged_ref, safe='')}")
    assert forged.status_code == 404
    assert client.get(f"/api/timeline/asset/{quote('thumbnail://256/' + forged_ref, safe='')}").status_code == 404
    assert outside.read_bytes() == b"private-file"


@pytest.mark.asyncio
async def test_cannot_claim_a_private_cover_by_reusing_its_hash(tmp_path, monkeypatch):
    from dataclasses import replace
    from httpx import ASGITransport, AsyncClient

    from magi.api.routers.memory import dependencies
    from magi.api.routers.memory.router import memory_router
    from magi.identity import CANONICAL_LOCAL_USER
    from magi.memory.l2.experiences.curation_drafts import DraftStore
    from memory.test_durable_forgetting import _build_memory, _event

    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        await memory.l1.store(replace(
            _event("restricted", content="private source"),
            user_id=CANONICAL_LOCAL_USER, metadata_json={"local_only": True},
        ))
        ref = ManualEntryAssetStore(media_root=tmp_path).store_bytes(b"image", content_type="image/png")
        owner = DraftStore(memory.l2.db_path, CANONICAL_LOCAL_USER)
        times = {"restricted": 10.0}
        key = await owner.create_draft("create", {}, times)
        draft = await owner.read_draft(key)
        await owner.edit(key, draft["revision"], {"user_cover_asset_ref": ref}, times)
        monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
        app = FastAPI()
        for name, router in (("timeline", timeline_router), ("memory", memory_router)):
            app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS[name]), prefix="/api/" + name)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/",
            headers={"x-magi-client-id": "paired"},
        ) as client:
            for value in (ref, f" {ref} "):
                period = await client.post("timeline/cover", json={
                    "scale": "day", "start": 0, "end": 20, "mode": "asset",
                    "source": "custom_upload", "asset_ref": value,
                })
                assert period.status_code == 404
            entry = {"body": "claim", "attachment_refs": [ref]}
            created = await client.post("memory/manual-entries", json={**entry, "entry_id": "me-copy"})
            assert created.status_code == 404
            updated = await client.patch("memory/manual-entries/me-copy", json=entry)
            assert updated.status_code == 404
    finally:
        await memory.shutdown()
