"""Synthetic provider snapshots with no connection to real playback or web history."""

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from magi.identity import CANONICAL_LOCAL_USER
from memory.test_durable_forgetting import _event

ZONE = ZoneInfo("Asia/Shanghai")


def instant(day: int, hour: int = 10, month: int = 7) -> float:
    return datetime(2024, month, day, hour, tzinfo=ZONE).timestamp()


def song(
    key,
    stamp,
    track,
    *,
    artist="Harbor",
    origin="album",
    connection="library",
    genre=None,
    blocked=False,
):
    provenance = {
        "track_id": track,
        "track_name": track,
        "artist_name": artist,
        "play_source": origin,
        "play_duration_sec": 232,
        "track_duration_ms": 232000,
        "evidence_type": "latest_track_update",
    }
    facts = [
        {"name": "music.track", "text": track},
        {"name": "music.track_id", "text": track},
        {"name": "music.artist", "text": artist},
        {"name": "music.artist_id", "text": artist},
    ]
    if genre:
        facts.append({"name": "music.genre", "text": genre})
    return replace(
        _event(key, content=track, timestamp=stamp, turn_id=key),
        user_id=CANONICAL_LOCAL_USER,
        source="netease_music",
        metadata_json={
            "source_connection_id": connection,
            "source_facets": facts,
            "exclude_from_llm": blocked,
            "activity_snapshot": {"title": track, "provenance": provenance},
        },
    )


def page(
    key,
    stamp,
    path,
    *,
    host="github.com",
    profile="work",
    connection="browser",
    title="Private page heading",
    labeled=False,
):
    url = f"https://{host}/{path}"
    return replace(
        _event(key, content=title, timestamp=stamp, turn_id=key),
        user_id=CANONICAL_LOCAL_USER,
        source="chrome_history",
        metadata_json={
            "source_connection_id": connection,
            "source_facets": [
                {"name": "browser.title", "text": title},
                {"name": "browser.domain", "text": host},
                {"name": "browser.url", "text": url},
            ],
            "activity_snapshot": {
                "title": title,
                "privacy_labels": ["private"] if labeled else [],
                "provenance": {"profile": profile, "canonical_url": url, "visit_id": key},
            },
        },
    )
