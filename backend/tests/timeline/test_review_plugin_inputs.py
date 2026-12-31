"""Exercise real plugin field names through L1 without opening any personal source."""

from datetime import date
import importlib
import json
import os
from pathlib import Path
import sys

import pytest

from _shared.album import album as album
from _shared.album_sources import ZONE, instant
from magi.awareness.ingestion_gateway import SourceIngestionGateway
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.period_originals import ReviewPeriod
from magi.memory.personal_history import PersonalHistory
from magi.memory.source_event_projection import build_source_memory_event
from magi.timeline.album.material import MaterialScope
from magi.timeline.album.materials import read_materials
from magi.timeline.album.review_editor import project


@pytest.fixture
def companion_sources(monkeypatch):
    sibling = Path(__file__).resolve().parents[4] / "magi-plugins"
    root = Path(os.environ.get("MAGI_PLUGINS_REPO", sibling)) / "plugins"
    packages = ("chrome-history", "browser_history_core", "netease_music", "git_activity")
    if not all((root / package).is_dir() for package in packages):
        pytest.skip("The companion source packages are required")
    monkeypatch.syspath_prepend(str(root))
    loaded = set(sys.modules)
    try:
        yield (
            importlib.import_module("chrome-history.source").ChromeHistoryTimelineSource(),
            importlib.import_module("netease_music.source").NeteaseMusicTimelineSource(),
            importlib.import_module("git_activity.source").GitActivitySource(),
        )
    finally:
        for name in set(sys.modules) - loaded:
            if name.partition(".")[0] in packages:
                sys.modules.pop(name, None)


async def test_companion_outputs_keep_verified_clues_and_local_only_fields(
    album, companion_sources
):
    chrome, music, git = companion_sources
    _, memory = album
    gateway = SourceIngestionGateway(event_bus=None, memory_committer=None)

    async def store(key, source, record):
        output = await source.build_output(record)
        # Bind the host connection as SourceBatchIngestor does after collection.
        identity = {"source_connection_id": "test-" + source.source_type}
        output.domain_payload.update(identity)
        output.provenance.update(identity)
        payload = await gateway._build_source_event_payload(
            source=source, output=output, metadata=None, allowed_edge_whitelist=[]
        )
        await memory.l1.store(build_source_memory_event(payload, event_id=key))

    url = "https://www.google.com/maps/dir/North+Park/Cedar+Cafe"
    route = dict(
        url=url,
        canonical_url=url,
        profile="Synthetic",
        title="North Park to Cedar Cafe",
        domain="google.com",
        transition="1",
        visit_id="11",
        visit_time=instant(6),
    )
    await store("route", chrome, route)
    await store("return", chrome, dict(route, visit_id="12", visit_time=instant(9)))
    await store(
        "reload", chrome, dict(route, transition="8", visit_id="13", visit_time=instant(11))
    )
    track = dict(
        track_id="42",
        artist_id="71",
        artist_name="River",
        album_id="82",
        album_name="Paper",
        track_name="Blue Lake",
        disc_number=1,
        track_number=4,
        source="artist",
        origin="artist",
        play_duration_sec=30,
        update_time=instant(7),
    )
    await store("track", music, track)
    await store(
        "radio",
        music,
        dict(
            track,
            update_time=instant(8),
            track_id="43",
            track_name="Cat",
            source="userfm",
            origin="personal_fm",
        ),
    )
    await store(
        "unnamed",
        music,
        dict(
            track_id="45",
            source="search",
            origin="search",
            update_time=instant(8, 11),
            play_duration_sec=20,
        ),
    )
    commit = dict(
        timestamp=instant(10),
        repo_path="/private/work/Portfolio",
        activity_type="commit",
        old_sha="b" * 40,
        new_sha="f" * 40,
        message="commit: Finish the print layout",
        operation_kind="commit",
    )
    await store("commit", git, git._finalize_session(git._new_session(commit, max_messages=3)))

    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    scope = MaterialScope(
        ReviewPeriod.month(date(2024, 7, 1), ZONE),
        frozenset({"browser", "music", "git"}),
        frozenset({"browser", "music"}),
    )
    result = await read_materials(history, scope)
    facts = {item.event_id: item.fact for item in result.originals}
    assert set(facts) == {"route", "return", "track", "radio", "commit"}
    assert facts["commit"].detail == "Finish the print layout"
    assert facts["track"].position == 4 and facts["track"].artist_key and facts["radio"].weak
    assert sum(row.missing_metadata for row in result.coverage) == 1
    prompt = project(result.permitted, ZONE)
    first, named, radio, last = json.loads(prompt)
    assert first[2:] == last[2:] == ["directions", route["title"], {"object": 1}]
    assert named[4]["position"] == 4 and radio[4]["origin"] == "radio"
    assert all(
        secret not in prompt
        for secret in ("http", "Synthetic", "Portfolio", "Finish the print", "test-")
    )
