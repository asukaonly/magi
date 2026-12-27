"""Host-stamped media projection for timeline fixtures."""

from magi.media.objects import EventImage


def image_metadata(key: str = "one") -> dict:
    return {
        "source_plugin_id": "album", "source_connection_id": "conn",
        "source_id": "album.local", "source_object_id": key,
        "source_object_version": "v1", "media_object": {"kind": "image", "role": "photo", "location": "River"},
        "source_evidence_ref": {"resource_id": key, "connection_id": "conn", "version": "v1"},
    }


def image_event(key: str = "one", *, when: float = 10.0) -> dict:
    return {
        "event_id": f"photo-{key}", "source": "album", "timestamp": when, "metadata": image_metadata(key),
    }


def image_ref(key: str = "one") -> str:
    image = EventImage.from_event(image_event(key))
    assert image is not None
    return image.asset_ref
