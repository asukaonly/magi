"""Source browsing on the public memory router, with isolated L1 and shared governance."""

from dataclasses import replace
from datetime import datetime, timezone

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio

from magi.api.routers.memory import dependencies, memory_router
from magi.api.routers.memory.l1.source_records import source_record
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.identity import CANONICAL_LOCAL_USER
from magi.media.objects import EventImage
from magi.memory.personal_history import PersonalHistory
from memory.test_durable_forgetting import _build_memory, _event


def _metadata(connection="home"):
    return {
        "source_connection_id": connection,
        "source_plugin_id": "photo-library",
        "source_id": "pictures",
        "source_object_id": "private-object",
        "source_object_version": "v1",
        "source_evidence_ref": {
            "connection_id": connection, "version": "v1", "resource_id": "private-evidence",
        },
        "media_object": {"kind": "image", "location": "Kyoto"},
        "source_facets": [{"name": "photo.count", "numeric": 3}],
        "raw_payload_ref": "file:///private",
    }


def _row(metadata):
    return {
        "event_id": "event1", "source": "library", "event_type": "SOURCE_EVENT",
        "timestamp": 50, "memory_domain": "external_activity", "retention_class": "compressible",
        "content": "the original", "importance_score": 0.5, "cognition_eligible": True,
        "correction_status": "uncorrected", "metadata_json": metadata,
    }


@pytest_asyncio.fixture
async def records(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    monkeypatch.setattr(dependencies, "_resolve_unified_memory", lambda: memory)
    app = FastAPI()
    app.include_router(
        _build_public_router(memory_router, _PUBLIC_ROUTE_METHODS["memory"]), prefix="/api/memory",
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test/api/memory/l1/",
            headers={"x-magi-client-id": "local-owner"},
        ) as client:
            yield client, memory
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_source_records_bind_visible_images_to_exact_accounts_and_devices(records):
    client, memory = records
    for minute, connection in enumerate(("home", "work", "local", "wrong-owner")):
        await memory.l1.store(replace(
            _event(connection, timestamp=datetime(2026, 3, 15, 0, minute, tzinfo=timezone.utc).timestamp(), content=f"Photo {connection}"),
            user_id="another-user" if connection == "wrong-owner" else CANONICAL_LOCAL_USER,
            source="library", media_path="file:///private",
            metadata_json={**_metadata(connection), "local_only": connection == "local"},
        ))
    query = {"source": "library", "timezone": "UTC", "start_date": "2026-03-15", "end_date": "2026-03-15"}
    result = await client.get("source-records", params=query)
    assert result.status_code == 200
    page = result.json()
    assert "private" not in result.text
    assert "total" not in page and not page["partial"] and page["next_cursor"] is None
    assert [row["event_id"] for row in page["items"]] == ["local", "work", "home"]
    for row in page["items"]:
        key = row["event_id"]
        expected = EventImage.from_event(await memory.l1.get_event(key))
        assert row["metadata_json"] == {"source_connection_id": key}
        assert row["presentation"] == {
            "kind": "photo", "photo_count": 3, "location": "Kyoto",
            "image": {
                "event_id": key, "source": "library", "connection_id": key, "asset_ref": expected.asset_ref,
            },
        }

    client.headers["x-magi-client-id"] = "paired"
    params = {**query, "query": "PHOTO", "limit": 1}
    first = (await client.get("source-records", params=params)).json()
    assert [row["event_id"] for row in first["items"]] == ["work"]
    assert first["next_cursor"]
    more = {**params, "cursor": first["next_cursor"]}
    second = (await client.get("source-records", params=more)).json()
    assert [row["event_id"] for row in second["items"]] == ["home"]
    assert second["next_cursor"] is None
    assert (await client.get("source-records", params={**more, "source_connection_id": "work"})).status_code == 409
    for override in (
        {"source": "other"}, {"source_connection_id": "local"},
        {"start_date": "2026-03-14", "end_date": "2026-03-14"},
    ):
        empty = await client.get("source-records", params={**query, **override})
        assert empty.json() == {"items": [], "next_cursor": None, "partial": False}
    for invalid in ({"query": "x" * 257}, {"query": "\x00"}, {"end_date": "2026-03-14"}):
        assert (await client.get("source-records", params={**query, **invalid})).status_code == 422
    client.headers["x-magi-client-id"] = "local-owner"
    assert (await client.get("source-records", params=more)).status_code == 409
    home = {**query, "source_connection_id": "home"}
    assert (await client.get("source-records", params=home)).json()["items"] == [page["items"][-1]]
    assert await memory.forget_source_event("home")
    assert not (await client.get("source-records", params=home)).json()["items"]
    client.headers["x-magi-collector-source"] = "library"
    assert (await client.get("source-records", params=query)).status_code == 403
    client.headers.clear()
    assert (await client.get("source-records", params=query)).status_code == 403


def test_music_uses_facets_and_only_an_evidence_bound_object_for_artwork():
    metadata = {
        **_metadata(), "album_cover_url": "https://example.com/cover.jpg",
        "source_facets": [
            {"name": "music.track", "text": "Song"}, {"name": "music.album", "text": "Collection"},
            {"name": "music.artist", "text": "Artist"}, {"name": "music.track_id", "text": "12345"},
        ],
    }
    expected = {"kind": "music", "title": "Song", "artist": "Artist", "album": "Collection"}
    record = source_record(_row(metadata))
    assert record.presentation.image.asset_ref.startswith("source-object://event1.")
    assert "https:" not in record.model_dump_json()
    for field, wrong in (("connection_id", "other"), ("version", "old")):
        invalid = {**metadata, "source_evidence_ref": {**metadata["source_evidence_ref"], field: wrong}}
        assert source_record(_row(invalid)).presentation.model_dump(exclude_unset=True) == expected
    del metadata["media_object"]
    assert source_record(_row(metadata)).presentation.model_dump(exclude_unset=True) == expected


@pytest.mark.parametrize("url", [
    "https://www.example.com/trip", "https://example.com/trip", "http://example.com/",
    "https://user:password@example.com/", "https://example.com@other.net/", "https://example.com.evil.net/",
    "https://[invalid/", "https://example.com\\@other.net/", "javascript:alert(1)", "file:///tmp/picture",
    "https://www.example.com/#/books/23", "https://example.com/docs/?q=7#section",
    "https://example.com:8240/", "http://www.example.com:8240/admin/?q=abc",
    "https://example.com/#access_token=secret", "https://example.com/" + "a" * 4096,
    None, {"url": "https://example.com/"},
])
def test_browser_only_offers_same_domain_https_navigation(url):
    metadata = {
        "browser_navigation": {"url": url},
        "source_connection_id": "mobile", "source_facets": [
            {"name": "browser.title", "text": "Trip"}, {"name": "browser.domain", "text": "example.com"},
            {"name": "browser.url", "text": "https://example.com/"}, {"name": "browser.visit_count", "numeric": 2},
        ],
    }
    record = source_record(_row(metadata)).presentation
    assert (record.kind, record.title, record.domain, record.visit_count) == ("browser", "Trip", "example.com", 2)
    accepted = (
        "https://www.example.com/trip", "https://example.com/trip",
        "https://www.example.com/#/books/23", "https://example.com/docs/?q=7#section",
    )
    assert record.open_url == (url if url in accepted else None)
    del metadata["browser_navigation"]
    assert source_record(_row(metadata)).presentation.open_url is None


def test_missing_ambiguous_and_corrected_evidence_has_only_original_text():
    for event in (
        _row({}), _row({"source_connection_id": "a", "source_facets": [{"name": "custom.render", "text": "html"}]}),
        _row({**_metadata(), "source_connection_id": ""}),
        _row({**_metadata(), "source_facets": [*_metadata()["source_facets"], {"name": "music.track", "text": "Song"}]}),
        {**_row(_metadata()), "correction_status": "unknown"},
        {**_row(_metadata()), "correction_status": "later_corrected"},
    ):
        record = source_record(event)
        assert record.content == "the original" and record.presentation is None


@pytest.mark.parametrize(("first", "other"), [
    ({"name": "music.track", "text": "A-B"}, {"name": "music.track", "text": "A B"}),
    ({"name": "music.track", "text": "First"}, {"name": "music.track", "text": "Second"}),
    ({"name": "browser.domain", "text": "example.com"}, {"name": "browser.domain", "text": "example.org"}),
    ({"name": "photo.count", "numeric": 3}, {"name": "photo.count", "numeric": 4}),
    ({"name": "photo.primary_location", "text": "Kyoto"}, {"name": "photo.primary_location", "text": "Uji"}),
])
def test_single_value_conflicts_hide_the_card_regardless_of_order(first, other):
    for sequence in ([first, other], [other, first]):
        record = source_record(_row({**_metadata(), "source_facets": sequence}))
        assert record.presentation is None and record.content == "the original"
    duplicate = source_record(_row({**_metadata(), "source_facets": [first, first]}))
    assert duplicate.presentation is not None


def test_repeated_locations_and_track_aliases_do_not_override_the_primary_fact():
    metadata = _metadata()
    metadata["source_facets"] = [
        {"name": "photo.location_name", "text": "Kyoto"},
        {"name": "photo.primary_location", "text": "Station"},
        {"name": "photo.location_name", "text": "Kyoto Prefecture"},
    ]
    assert source_record(_row(metadata)).presentation.location == "Station"
    metadata["source_facets"] = [
        {"name": "music.track_alias", "text": "Ocean"},
        {"name": "music.track", "text": "Sea"},
        {"name": "music.track_alias", "text": "Waves"},
    ]
    assert source_record(_row(metadata)).presentation.title == "Sea"
    metadata["source_facets"].extend([
        {"name": "music.album", "text": "Night"}, {"name": "music.album", "text": "Day"},
    ])
    assert source_record(_row(metadata)).presentation is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("zone", "day", "first", "until"), [
    ("Asia/Shanghai", "2026-03-15", "2026-03-14T16:00Z", "2026-03-15T16:00Z"),
    ("America/New_York", "2026-03-08", "2026-03-08T05:00Z", "2026-03-09T04:00Z"),
    ("America/New_York", "2026-11-01", "2026-11-01T04:00Z", "2026-11-02T05:00Z"),
])
async def test_source_record_dates_follow_viewer_calendar(records, zone, day, first, until):
    client, memory = records
    start = datetime.fromisoformat(first.replace("Z", "+00:00")).timestamp()
    end = datetime.fromisoformat(until.replace("Z", "+00:00")).timestamp()
    for key, stamp in (("before", start - 1), ("first", start), ("last", end - 1), ("after", end)):
        await memory.l1.store(replace(
            _event(key, timestamp=stamp, content=key), source="library", user_id=CANONICAL_LOCAL_USER,
        ))
    dates = {"source": "library", "start_date": day, "end_date": day, "limit": 1}
    for invalid in ({}, {"timezone": "Some/Unknown"}, {"timezone": "../UTC"}):
        assert (await client.get("source-records", params={**dates, **invalid})).status_code == 422
    params = {**dates, "timezone": zone}
    page = (await client.get("source-records", params=params)).json()
    assert [item["event_id"] for item in page["items"]] == ["last"]
    assert page["next_cursor"]
    more = {**params, "cursor": page["next_cursor"]}
    assert (await client.get("source-records", params={**more, "timezone": "UTC"})).status_code == 409
    page = (await client.get("source-records", params=more)).json()
    assert [item["event_id"] for item in page["items"]] == ["first"]
    assert page["next_cursor"] is None


@pytest.mark.asyncio
async def test_source_labels_are_governed_scoped_and_matched_before_pagination(records):
    client, memory = records
    client.headers["x-magi-client-id"] = "paired"
    for i, key in enumerate(("old", "new", "foreign", "private", "conflict", "deleted", "unbound")):
        fields = [
            {"name": "music.track", "text": "Sea"},
            {"name": "music.artist", "text": "Sol"},
            {"name": "music.album", "text": "Night Sky"},
            {"name": "provider.extra", "text": "undisclosed"},
        ]
        if key == "conflict":
            fields.append({"name": "music.track", "text": "Other"})
        await memory.l1.store(replace(
            _event(key, timestamp=1_720_000_000.0 + i, content="Sea by Sol (Waves)"),
            source="stream", user_id=CANONICAL_LOCAL_USER, metadata_json={
                "source_facets": fields, "local_only": key == "private",
                "source_connection_id": "work" if key == "foreign" else "" if key == "unbound" else "home",
                "raw_payload_ref": "private-marker",
            },
        ))
    assert await memory.forget_source_event("deleted")
    params = {"source": "stream", "source_connection_id": "home", "limit": 1, "query": "IGHT sk"}
    page = (await client.get("source-records", params=params)).json()
    assert [item["event_id"] for item in page["items"]] == ["new"]
    assert page["items"][0]["presentation"]["album"] == "Night Sky"
    assert page["next_cursor"]
    more = {**params, "cursor": page["next_cursor"]}
    assert (await client.get("source-records", params={**more, "source_connection_id": "work"})).status_code == 409
    second = (await client.get("source-records", params=more)).json()
    assert [item["event_id"] for item in second["items"]] == ["old"]
    assert second["next_cursor"] is None
    for hidden in ("undisclosed", "private-marker", "Other"):
        assert not (await client.get("source-records", params={**params, "query": hidden})).json()["items"]
    for word in ("Sea", "Sol", "Waves"):
        assert (await client.get("source-records", params={**params, "query": word})).json()["items"]
    combined = (await client.get("source-records", params={"source": "stream", "query": "Night"})).json()
    assert [item["event_id"] for item in combined["items"]] == ["foreign", "new", "old"]
    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="paired")
    originals, _, _ = await history.page(source_type="stream", query="Night")
    assert not originals
