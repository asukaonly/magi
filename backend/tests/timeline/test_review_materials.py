"""Authorized review inputs are independent of passive highlights or model preferences."""

from dataclasses import replace
from datetime import date

import pytest

from _shared.album import REFLECTION, album as album, note_services as note_services
from _shared.album_sources import ZONE, instant, page, song
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.l2.experiences.organization import OrganizationStore
from magi.memory.period_originals import ReviewPeriod
from magi.memory.personal_history import PersonalHistory
from magi.memory.seal_store import SealStore
from magi.timeline.album import materials
from magi.timeline.album.material import MaterialScope
from magi.timeline.album.material_facts import material_fact
from magi.timeline.album.materials import read_materials
from memory.test_durable_forgetting import _event

JULY = ReviewPeriod.month(date(2024, 7, 1), ZONE)


def _owner(memory, device="local-owner"):
    return PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id=device)


def _chat(key, day, text):
    return replace(
        _event(key, turn_id=key, message_id=key, timestamp=instant(day), content=text),
        user_id=CANONICAL_LOCAL_USER,
    )


def _verified_page(key, day, title="From North Park to Cedar Cafe"):
    record = page(
        key, instant(day), "maps/dir/unused?x=secret-value", host="google.com", title=title
    )
    fields = {
        "page_key": "a" * 64,
        "navigation": "link",
        "page_kind": "directions",
        "route_start": "North Park",
        "route_end": "Cedar Cafe",
    }
    record.metadata_json["activity_snapshot"]["provenance"].update(fields)
    record.metadata_json["source_facets"].extend(
        {"name": f"browser.{name}", "text": value} for name, value in fields.items()
    )
    return record


async def test_detailed_review_uses_every_authorized_original_with_separate_model_grants(album):
    _, memory = album
    owner = _owner(memory)
    first = _verified_page("map-1", 13)
    other = _verified_page("map-2", 15)
    unknown = song("missing", instant(3), "No track", blocked=True)
    unknown.metadata_json["activity_snapshot"]["provenance"]["metadata_status"] = "missing"
    git_record = replace(
        _chat("commit", 11, "Local operation"),
        source="git_activity",
        metadata_json={
            "source_connection_id": "machine",
            "activity_snapshot": {
                "provenance": {
                    "operation_kind": "commit",
                    "repo_name": "album",
                    "repo_path": "/private/work",
                    "representative_messages": ["commit: Restore calendar navigation"],
                }
            },
            "source_facets": [
                {"name": "git.operation", "text": "commit"},
                {"name": "git.repository_key", "text": "c" * 64},
            ],
        },
    )
    for row in [
        first,
        other,
        unknown,
        git_record,
        song("fm", instant(5), "River", origin="userfm"),
        song("local-music", instant(6), "Song", blocked=True),
        _chat("ask-1", 17, "我最近在听什么歌？"),
        _chat("ask-2", 19, "我最近在听什么歌？"),
        _chat("code", 17, "git status"),
        _chat("complaint", 17, "烦死了"),
        replace(_chat("assistant", 18, "Generated"), author_type="assistant"),
        page("secret", instant(20), "profile", title="Someone else", labeled=True),
    ]:
        await memory.l1.store(row)
    grant = MaterialScope(
        JULY,
        frozenset({"chat", "music", "browser", "git"}),
        frozenset({"browser", "chat", "music"}),
    )
    async with memory.memory_operation_guard():
        result = await read_materials(owner, grant)
    assert not result.partial
    assert list(result.originals) == sorted(
        result.originals, key=lambda row: (row.timestamp, row.event_id)
    )
    rows = {item.event_id: item for item in result.originals}
    assert set(rows) == {
        "first",
        "second",
        "private",
        "ask-1",
        "ask-2",
        "fm",
        "local-music",
        "map-1",
        "map-2",
        "commit",
    }
    assert rows["map-1"].fact.kind == "directions"
    assert rows["map-1"].fact.object_key == rows["map-2"].fact.object_key
    assert rows["fm"].fact.weak
    assert rows["commit"].fact.detail == "Restore calendar navigation"
    assert not any(
        text in str(result)
        for text in ("secret-value", "/private/work", "https://", "Someone else")
    )
    assert {item.event_id for item in result.permitted} == {
        "first",
        "second",
        "ask-1",
        "ask-2",
        "map-1",
        "map-2",
        "fm",
    }
    report = {row.family: row for row in result.coverage}
    assert report["music"].missing_metadata == 1
    assert report["git"].readable == 1 and report["git"].shareable == 0
    assert report["chat"].readable == 5 and report["chat"].shareable == 4
    narrow = MaterialScope(JULY, frozenset({"chat"}))
    paired = await read_materials(_owner(memory, "paired"), narrow)
    assert {row.event_id for row in paired.originals} == {"ask-1", "ask-2", "first", "second"}
    assert not paired.permitted
    await SealStore(owner).seal("ask-1")
    await OrganizationStore(memory.memory_db_path, owner.user_id).respond("less", ["ask-2"], None)
    updated = await read_materials(owner, narrow)
    assert {row.event_id for row in updated.originals} == {"first", "second", "private"}


async def test_no_calendar_or_title_quota_and_report_truncated_source(album, monkeypatch):
    _, memory = album
    owner = _owner(memory)
    for i in range(102):
        await memory.l1.store(
            page(
                f"page-{i}", instant(13) + i, "cafe", host="example.org", title="Cafe opening hours"
            )
        )
    both = frozenset({"browser", "chat"})
    grant = MaterialScope(JULY, both, both)
    result = await read_materials(owner, grant)
    assert len(result.originals) == 105 and len(result.permitted) == 104
    assert not result.partial
    assert not any(row.fact.object_key for row in result.originals)
    monkeypatch.setattr(materials, "_SOURCE_PAGES", 1)
    limited = await read_materials(owner, grant)
    assert limited.partial and len(limited.originals) == 103
    assert [row.family for row in limited.coverage if row.partial] == ["browser"]


@pytest.mark.parametrize(
    "label",
    [
        "Sign in",
        "付款验证码 123456",
        "Open /Users/a/private.log",
        "Hello <me@example.org>",
        "https://example.com/home",
        "My bank statement 123456789012",
        "Inbox - Jean",
    ],
)
def test_inappropriate_page_headings_do_not_enter_review(label):
    row = dict(_verified_page("check", 2, label).to_dict(), correction_status="uncorrected")
    assert material_fact(row, "browser", ZONE, CANONICAL_LOCAL_USER) is None


def test_disallow_implicit_sharing_and_preserve_only_verified_replies():
    with pytest.raises(ValueError):
        MaterialScope(JULY, frozenset({"browser"}), frozenset({"chat"}))
    with pytest.raises(ValueError):
        MaterialScope(JULY, frozenset({"git"}), frozenset({"git"}))
    imported = dict(
        _chat("reply", 1, "Let's go again").to_dict(),
        source="history_import",
        session_id="room",
        correction_status="uncorrected",
        metadata_json={
            "history_import": {
                "historical": True,
                "timestamp_confidence": "exact",
                "speaker_role": "user",
                "source_role": "user",
                "source_id": "example",
                "file_fingerprint": "file",
                "message_key": "3",
                "parent_message_key": "1",
            }
        },
    )
    reply = material_fact(imported, "chat", ZONE, CANONICAL_LOCAL_USER)
    assert reply.message_key and reply.reply_to and reply.message_key != reply.reply_to
    link = imported["metadata_json"]["history_import"]
    link.update(message_key="1", parent_message_key="")
    parent = material_fact(imported, "chat", ZONE, CANONICAL_LOCAL_USER)
    assert reply.reply_to == parent.message_key and not parent.reply_to
    imported["session_id"] = "other"
    assert reply.reply_to != material_fact(imported, "chat", ZONE, CANONICAL_LOCAL_USER).message_key
    link.update(speaker_role="external")
    assert material_fact(imported, "chat", ZONE, CANONICAL_LOCAL_USER) is None


def test_merged_visit_is_one_title_and_never_a_verified_return():
    row = dict(_verified_page("merged", 23).to_dict(), correction_status="uncorrected")
    meta = row["metadata_json"]
    provenance = meta["activity_snapshot"]["provenance"]
    provenance["merged_visit_count"] = 8
    meta["source_facets"].append({"name": "browser.visit_count", "numeric": 8})
    fact = material_fact(row, "browser", ZONE, CANONICAL_LOCAL_USER)
    assert fact.kind == "title" and fact.origin == "grouped"
    assert not fact.object_key and fact.text == "From North Park to Cedar Cafe"
    provenance["transition"] = str(0x20000008)
    assert material_fact(row, "browser", ZONE, CANONICAL_LOCAL_USER) is None


async def test_living_note_tracks_current_projection_and_separate_model_permission(
    album, note_services
):
    from datetime import datetime
    from magi.core.sqlite import sqlite_connection_async

    client, memory = album
    response = await client.post("reflections", json=REFLECTION)
    assert response.status_code == 200
    entry = await note_services.store.get(REFLECTION["entry_id"])
    period = ReviewPeriod.month(
        datetime.fromtimestamp(response.json()["event_at"], ZONE).date(), ZONE
    )
    both = frozenset({"notes"})
    owner = _owner(memory)
    scope = MaterialScope(period, both, both)
    review = await read_materials(owner, scope)
    assert [row.fact.text for row in review.originals] == [entry.body]
    assert not review.permitted
    async with sqlite_connection_async(memory.memory_db_path) as db:
        await db.execute(
            "UPDATE manual_entries SET delete_requested_at=1 WHERE entry_id=?", (entry.entry_id,)
        )
        await db.commit()
    assert not (await read_materials(owner, scope)).originals
