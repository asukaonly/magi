"""Check one source revision across browsing, media discovery, and original reads."""

from unittest.mock import AsyncMock, Mock

import pytest

from _shared.source_images import image_event, image_ref
from magi.events.source_presentation import source_facts
from magi.media.adapters import ObjectMediaSource
from magi.memory.l2.experiences.reading_images import member_images
from magi.timeline.assets import TimelineAssets
from magi.timeline.cluster_builder import TimelineClusterBuilder


def _event(role=None, family=None):
    event = {**image_event(), "correction_status": "uncorrected"}
    metadata = event["metadata"]
    metadata["media_object"] = {"kind": "image"}
    if role is not None:
        metadata["media_object"]["role"] = role
    if family == "music":
        metadata["source_facets"] = [{"name": "music.track", "text": "Sea"}]
    if family == "photo":
        metadata["source_facets"] = [{"name": "photo.count", "numeric": 1}]
    return event


@pytest.mark.parametrize(("role", "family", "expected"), [
    ("photo", None, "photo"),
    (None, "photo", "photo"),
    (None, "music", "album_art"),
    ("album_art", "music", "album_art"),
    ("photo", "music", None),
    ("album_art", "photo", None),
    ("album_art", None, None),
    ("unknown", "photo", None),
    (None, None, None),
])
@pytest.mark.asyncio
async def test_media_role_limits_usage_without_changing_the_evidence(role, family, expected):
    event = _event(role, family)
    facts = source_facts(event)
    assert (facts.image_role if facts else None) == expected
    reader = Mock(read=AsyncMock(return_value=(b"data", "image/png")))
    service = TimelineAssets(uploads=None, references=None, covers=None, sources=reader)
    history = Mock(originals=AsyncMock(return_value=[event]))
    received = await service.read(image_ref(), history)
    if expected:
        assert received == (b"data", "image/png")
        assert reader.read.await_args.args[0].asset_ref == facts.image.asset_ref == image_ref()
    else:
        assert received is None
        reader.read.assert_not_awaited()

    query = AsyncMock(return_value=[event])
    adapter = ObjectMediaSource(l1_store=Mock(query_events=query), source_types=lambda: ["album"])
    eligible = expected == "photo"
    windows = await adapter.windows_with_assets([(0, 20)])
    assert windows == ({(0, 20)} if eligible else set())
    assets = await adapter.list_assets(start=0, end=20)
    assert [item["ref"] for item in assets] == ([image_ref()] if eligible else [])
    representative = TimelineClusterBuilder._extract_representative_asset_ref([event])
    assert representative == (image_ref() if eligible else "")
    members = await member_images(":memory:", {event["event_id"]: event})
    assert [row["asset_ref"] for row in members.get(event["event_id"], [])] == ([image_ref()] if eligible else [])


@pytest.mark.asyncio
async def test_role_change_while_reading_retires_the_inflight_image():
    history = Mock(originals=AsyncMock(side_effect=[[_event("photo")], [_event("album_art", "music")]]))
    reader = Mock(read=AsyncMock(return_value=(b"data", "image/png")))
    service = TimelineAssets(uploads=None, references=None, covers=None, sources=reader)
    assert await service.read(image_ref(), history) is None
    reader.read.assert_awaited_once()
