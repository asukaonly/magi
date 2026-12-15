from unittest.mock import AsyncMock, Mock

import pytest

from _shared.source_images import image_event, image_ref
from magi.media.adapters import ObjectMediaSource
from magi.media.objects import EventImage


@pytest.mark.asyncio
async def test_source_filter_tracks_registration_without_scanning_non_media_events():
    sources = []
    query = AsyncMock(return_value=[image_event(), image_event("two", when=15)])
    adapter = ObjectMediaSource(l1_store=Mock(query_events=query), source_types=lambda: list(sources))
    assert await adapter.list_assets(start=1, end=20) == []
    query.assert_not_called()
    sources.append("album")
    assert await adapter.list_assets(start=1, end=20) == [
        {"ref": image_ref(), "timestamp": 10, "location": "River"},
        {"ref": image_ref("two"), "timestamp": 15, "location": "River"},
    ]
    query.assert_awaited_once_with(source_filters=["album"], start_time=1, end_time=20, limit=500)
    assert await adapter.windows_with_assets([(0, 9), (10, 14), (15, 16)]) == {(10, 14), (15, 16)}
    sources.clear()
    assert await adapter.windows_with_assets([(0, 20)]) == set()
    assert query.await_count == 2


def test_image_references_are_bound_to_evidence_without_locations_or_source_identifiers():
    event = image_event()
    assert EventImage.event_for_ref(image_ref()) == "photo-one"
    assert "album" not in image_ref()
    assert "River" not in image_ref()
    event["metadata"]["source_evidence_ref"]["resource_id"] = "different"
    assert EventImage.from_event(event).asset_ref != image_ref()
    event["metadata"]["source_evidence_ref"]["connection_id"] = "other"
    assert EventImage.from_event(event) is None
    assert EventImage.from_event({"asset_ref": "file:///source", "metadata": {}}) is None
    assert EventImage.from_event({**image_event(), "correction_status": "superseded"}) is None
