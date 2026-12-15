
from _shared.memory_stores import build_l1_store
import sqlite3

import pytest

from magi.memory.event_contracts import (
    IngestTarget,
    MemoryDomain,
    MemoryEvent,
    RetentionClass,
    TomDepth,
)
from magi.memory.l1.storage.source_facets import L1_SOURCE_FACETS_TABLE


def _migrated_l1_db_path(tmp_path):
    from magi.db.runner import MIGRATION_TARGETS, run_upgrade_head
    from magi.utils.runtime import RuntimePaths

    runtime_paths = RuntimePaths(base_dir=tmp_path / "runtime")
    l1_target = next(target for target in MIGRATION_TARGETS if target.name == "l1")

    run_upgrade_head(runtime_paths, targets=(l1_target,))
    return runtime_paths.l1_memory_db_path


def _photo_event(event_id: str, content: str, *, timestamp: float) -> MemoryEvent:
    return MemoryEvent(
        event_id=event_id,
        correlation_id=f"corr-{event_id}",
        timestamp=timestamp,
        created_at=timestamp,
        event_type="PhotoLibrarySession",
        source="photo_library_apple_photos",
        source_item_id=event_id,
        memory_domain=MemoryDomain.EXTERNAL_ACTIVITY,
        ingest_target=IngestTarget.L1_ONLY,
        cognition_eligible=True,
        tom_depth=TomDepth.NONE,
        retention_class=RetentionClass.PERMANENT,
        session_id="session-1",
        turn_id=None,
        user_id="user-1",
        task_id=None,
        content=content,
        author_type="external",
        content_type="observation",
        importance_score=0.5,
        level=20,
        metadata_json={
            "source": "photo_library_apple_photos",
            "source_facets": [
                {"name": "photo.count", "numeric": 3},
                {"name": "photo.location_name", "text": "Tiankongzhicheng, Hangzhou, Zhejiang, China"},
                {"name": "photo.location_alias", "text": "Sky Tengji, Wuchang Subway Station Entrance & Exit B, Hangzhou"},
            ],
            "representative_photos": [
                {
                    "asset_local_id": f"apple-photos:{event_id}",
                    "location_name": " Tiankongzhicheng,  Hangzhou, Zhejiang, China ",
                    "apple_photos_place_address": "Sky Tengji, Wuchang Subway Station Entrance & Exit B, Hangzhou",
                    "latitude": 30.2901,
                    "longitude": 120.0402,
                }
            ],
            "projection": {
                "retrieval_terms": [
                    "photo_library",
                    "session",
                    "geo",
                    "Tiankongzhicheng, Hangzhou, Zhejiang, China",
                    "Sky Tengji, Wuchang Subway Station Entrance & Exit B, Hangzhou",
                ]
            },
        },
    )


@pytest.mark.asyncio
async def test_l1_source_facets_are_indexed_for_photo_events(tmp_path) -> None:
    db_path = _migrated_l1_db_path(tmp_path)
    store = build_l1_store(db_path=str(db_path), vector_enabled=False)
    await store.initialize()

    event = _photo_event(
        "evt-photo-1",
        "照片记录：用 iPhone 13 Pro Max 在 Tiankongzhicheng 拍摄了 3 张照片。",
        timestamp=1_702_000_000.0,
    )
    await store.store(event)

    facets = await store.list_source_facets(event_id="evt-photo-1")
    names = {(facet["facet_name"], facet["normalized_text_value"]) for facet in facets}

    assert ("photo.location_name", "tiankongzhicheng hangzhou zhejiang china") in names
    assert (
        "photo.location_alias",
        "sky tengji wuchang subway station entrance exit b hangzhou",
    ) in names
    assert any(
        facet["facet_name"] == "photo.count" and facet["numeric_value"] == 3 for facet in facets
    )


def test_extract_source_facets_accepts_plugin_source_facets_contract() -> None:
    from magi.memory.l1.source_facets import extract_source_facets

    event = _photo_event(
        "evt-facet-contract",
        "Visited Example docs.",
        timestamp=1_710_000_000.0,
    )
    event.source = "browser_history"
    event.metadata_json = {
        "source_facets": [
            {"name": "browser.domain", "text": "example.com"},
            {"name": "browser.visit_count", "numeric": 3},
        ]
    }

    facets = extract_source_facets(event)

    assert ("browser.domain", "example com") in {
        (facet.facet_name, facet.normalized_text_value) for facet in facets
    }
    assert any(
        facet.facet_name == "browser.visit_count" and facet.numeric_value == 3 for facet in facets
    )


@pytest.mark.asyncio
async def test_l1_source_facets_are_backfilled_for_browser_and_music_events(tmp_path) -> None:
    db_path = _migrated_l1_db_path(tmp_path)
    store = build_l1_store(db_path=str(db_path), vector_enabled=False)
    await store.initialize()

    browser_event = _photo_event(
        "evt-browser-1", "Visited Example docs.", timestamp=1_710_000_000.0
    )
    browser_event.source = "chrome_history"
    browser_event.event_type = "BrowserHistoryVisit"
    browser_event.metadata_json = {
        "source_facets": [
            {"name": "browser.domain", "text": "example.com"},
            {"name": "browser.title", "text": "Example docs"},
            {"name": "browser.visit_count", "numeric": 3},
        ],
        "domain": "example.com",
        "canonical_url": "https://example.com/docs",
        "title": "Example docs",
        "merged_visit_count": 3,
    }
    music_event = _photo_event(
        "evt-music-1", "Listened to Song A by Artist A.", timestamp=1_711_000_000.0
    )
    music_event.source = "netease_music"
    music_event.event_type = "NeteaseMusicPlay"
    music_event.metadata_json = {
        "source_facets": [
            {"name": "music.track", "text": "Song A"},
            {"name": "music.artist", "text": "Artist A"},
        ],
        "track_name": "Song A",
        "artist_name": "Artist A",
        "album_name": "Album A",
        "play_duration_sec": 180,
    }

    await store.store(browser_event)
    await store.store(music_event)

    assert await store.list_source_facets(limit=50)
    with sqlite3.connect(db_path) as db:
        db.execute(f"DELETE FROM {L1_SOURCE_FACETS_TABLE}")
    assert await store.list_source_facets(limit=50) == []
    assert await store.rebuild_source_facets(batch_size=1) == {"processed": 2, "indexed": 2}
    facets = await store.list_source_facets(limit=50)
    facet_keys = {
        (facet["event_id"], facet["facet_name"], facet["normalized_text_value"]) for facet in facets
    }

    assert ("evt-browser-1", "browser.domain", "example com") in facet_keys
    assert ("evt-browser-1", "browser.title", "example docs") in facet_keys
    assert ("evt-music-1", "music.track", "song a") in facet_keys
    assert ("evt-music-1", "music.artist", "artist a") in facet_keys
    await store.shutdown()

def test_only_explicit_bounded_structured_facets_are_indexed():
    from magi.memory.l1.source_facets import extract_source_facets

    event = _photo_event("a", "Chrome 浏览 Example", timestamp=123)
    event.source = "chrome_history"
    event.metadata_json = {"domain": "not-declared.example", "source_facets": [
        {"name": "browser.title", "text": "Stored"},
        {"name": "browser.title", "text": "stored"},
        {"name": "wrong key", "text": "Ignored"},
        {"name": "invalid", "numeric": float("inf")},
        {"name": "huge", "text": "a" * 4097},
    ]}
    assert [facet.facet_name for facet in extract_source_facets(event)] == ["browser.title"]
    event.metadata_json["source_facets"] = [{"name": "test", "text": str(i)} for i in range(500)]
    assert len(extract_source_facets(event)) == 128
