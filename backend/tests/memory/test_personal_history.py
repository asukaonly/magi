"""Actual L1 and archive reads without models or external user state."""
from dataclasses import replace
import time

import aiosqlite
import pytest

from magi.memory.history_discovery import AnchorUnavailable, discover
from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.l2.experiences.authority import evidence
from magi.memory.personal_history import HistoryChanged, PersonalHistory
from magi.memory.privacy_filter import should_exclude_event_from_llm
from .test_durable_forgetting import _build_memory, _event


@pytest.fixture
async def history(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        yield PersonalHistory(memory, user_id="u1", client_id="local-owner")
    finally:
        await memory.shutdown()


async def add(history, key, timestamp=10000.0, *, user="u1", content="京都", source="browser", **metadata):
    await history.memory.l1.store(replace(
        _event(key, timestamp=timestamp, content=content, session_id=key, turn_id=key),
        source=source, user_id=user, metadata_json=metadata,
    ))


async def test_route_to_cross_session_music_and_device_policy(history):
    await add(history, "route", activity_snapshot={"title": "地铁路线"}, exclude_from_llm=True, source_connection_id="A")
    await add(history, "song", 10010, source="music", content="月光", local_only=True)
    await add(history, "outsider", 10008, user="other")
    await add(history, "boundary", 8200)
    await add(history, "other", 8100)
    page = await history.find(query="路线", source_connection_id="A")
    assert [item["event_id"] for item in page["events"]] == ["route"]
    assert page["events"][0]["match"] == "title"
    assert should_exclude_event_from_llm((await history.originals(["route"]))[0], is_local_provider=False)
    nearby = await history.around("route")
    assert [item["event_id"] for item in nearby["before"]] == ["boundary"]
    assert [item["content"] for item in nearby["after"]] == ["月光"]
    remote = PersonalHistory(history.memory, user_id="u1", client_id="paired")
    assert (await remote.around("route"))["after"] == []
    assert await remote.around("song") is None
    assert await history.around("outsider") is None
    with bind_retained_scope(RetainedSourceScope(("B",), lambda row: row["metadata_json"].get("source_connection_id") == "B")):
        assert await history.around("route") is None


async def test_local_reader_still_checks_owner_and_predicates(history, monkeypatch):
    from unittest.mock import Mock

    from magi.memory import personal_history

    await add(history, "local", activity_snapshot={"allow_remote_read": False})
    row, = await history.originals(["local"])
    check = Mock(wraps=personal_history.requires_local_device)
    monkeypatch.setattr(personal_history, "requires_local_device", check)
    assert history.allowed(row)
    assert not history.allowed({**row, "user_id": "other"})
    assert not history.allowed({**row, "metadata_json": {"memory_owner_user_id": "other"}})
    assert not history.allowed({**row, "deleted_at": 10})
    with bind_retained_scope(RetainedSourceScope(("deny",), lambda _: False)):
        assert not history.allowed(row)
    check.assert_not_called()
    paired = PersonalHistory(history.memory, user_id="u1", client_id="paired")
    assert not paired.allowed(row)
    check.assert_called()


async def test_manual_note_search_and_draft_show_distinguishing_text(history):
    for key, body in (("train", "Check train schedules\nto Kyoto"), ("map", "Get a map")):
        await add(history, key, source="manual_entry", content=body, activity_snapshot={
            "title": "Your note", "source_type": "manual_entry", "summary": body,
        })
    page = await history.find(query="Kyoto")
    assert len(page["events"]) == 1
    row = page["events"][0]
    assert row["title"] == "Check train schedules to Kyoto"
    assert row["match"] == "content" and row["content"] == "Check train schedules\nto Kyoto"
    assert (await history.find(query="Your note"))["events"] == []
    previews = {e["event_id"]: evidence(e) for e in await history.originals(["train", "map"])}
    assert previews["train"]["content_preview"] == row["title"]
    assert previews["map"]["content_preview"] == "Get a map"
    assert previews["map"]["correction_status"] == "uncorrected"


async def test_full_page_uses_one_active_lookahead_and_caps_archive_requests(history, monkeypatch):
    for index in range(105):
        await add(history, f"record-{index:03}")
    requests = []
    read = history._batch

    async def observe(query, *, archived, anchor=None):
        requests.append((archived, query.limit))
        return await read(query, archived=archived, anchor=anchor)

    monkeypatch.setattr(history, "_batch", observe)
    first, cursor, partial = await history.page(limit=100, include_archived=True)
    assert len(first) == 100 and cursor and not partial
    assert requests == [(False, 101), (True, 100)]
    last, cursor, partial = await history.page(limit=100, cursor=cursor, include_archived=True)
    assert not cursor and not partial
    assert [row["event_id"] for row in first + last] == [f"record-{i:03}" for i in range(104, -1, -1)]


async def test_tied_history_and_window_continue_without_late_arrivals(history):
    ids = [f"event-{i:03}" for i in range(120)]
    for key in ids:
        await add(history, key)
    first, token, partial = await history.page(query="京都", limit=18)
    assert not partial and token
    await add(history, "event-050a")
    with pytest.raises(HistoryChanged):
        await history.page(query="different", cursor=token, limit=18)
    with pytest.raises(HistoryChanged):
        await PersonalHistory(history.memory, user_id="u1", client_id="other").page(query="京都", cursor=token)
    while token:
        page, token, _ = await history.page(query="京都", cursor=token, limit=18)
        first.extend(page)
    assert [row["event_id"] for row in first] == ids[::-1]
    around = await history.around("event-060", limit=5)
    assert [item["event_id"] for item in around["before"]] == ids[55:60]
    assert [item["event_id"] for item in around["after"]] == ids[61:66]
    forward = await history.around("event-060", after_cursor=around["after_cursor"], limit=5)
    assert not forward["before"]
    assert [item["event_id"] for item in forward["after"]] == ids[66:71]
    with pytest.raises(HistoryChanged):
        await history.around("event-060", before_cursor=around["after_cursor"])
    await history.memory.forget_source_event("event-060")
    assert await history.around("event-060", before_cursor=around["before_cursor"]) is None


async def test_corrections_never_override_withdrawal(history):
    await add(history, "old")
    await add(history, "new", local_only=True)
    async with aiosqlite.connect(history.memory.memory_db_path) as db:
        await db.execute("""INSERT INTO memory_corrections(
            correction_id,request_id,actor_id,target_kind,target_id,slot_key,claim_fingerprint,
            correction_kind,before_json,source_event_id,created_at
        ) VALUES('fix','request','u1','assertion','target','slot','finger','record_error','{}','new',1)""")
        await db.execute("""INSERT INTO memory_correction_evidence_events(correction_id,event_id,target_kind,created_at)
            VALUES('fix','old','assertion',1)""")
        await db.commit()
    old = (await history.originals(["old"]))[0]
    assert old["correction_status"] == "later_corrected" and old["correction_event_id"] == "new"
    remote = PersonalHistory(history.memory, user_id="u1", client_id="paired")
    assert (await remote.originals(["old"]))[0]["correction_event_id"] is None
    with pytest.raises(AnchorUnavailable):
        await discover(history, anchor_event_id="old")
    result = await discover(history, query="京都")
    assert [item["event"]["event_id"] for item in result["candidates"]] == ["new"]
    await history.memory.forget_source_event("old")
    assert not await history.originals(["old"])


async def test_archive_opt_in_order_and_window(history):
    for index in range(6):
        key = f"a{index}"
        await add(history, key, 10000 + index)
        if index:
            raw = await history.memory.l1.get_event(key)
            await history.memory._archive_l1_event(raw, archived_at=time.time())
            await history.memory.l1.mark_deleted(key)
    assert [item["event_id"] for item in (await history.page())[0]] == ["a0"]
    query = await history.find(query="京都", include_archived=True, limit=2)
    assert [row["event_id"] for row in query["events"]] == ["a5", "a4"]
    assert query["coverage"] == "complete"
    live = await discover(history, query="京都")
    assert [item["event"]["event_id"] for item in live["candidates"]] == ["a0"]
    expanded = await discover(history, query="京都", include_archived=True)
    assert len(expanded["candidates"]) == 6
    assert sum(item["event"]["archived"] for item in expanded["candidates"]) == 5
    assert await history.around("a2") is None
    nearby = await history.around("a2", include_archived=True, limit=2)
    assert [row["event_id"] for row in nearby["before"]] == ["a0", "a1"]
    assert [row["event_id"] for row in nearby["after"]] == ["a3", "a4"]
    next_page = await history.around("a2", include_archived=True, after_cursor=nearby["after_cursor"])
    assert [row["event_id"] for row in next_page["after"]] == ["a5"]


async def test_find_keeps_active_experiences_across_archive_and_checks_one_member_against_all_filters(history):
    await add(history, "train", 1000, source_connection_id="A", content="Train")
    await add(history, "song", 3000, source="music", source_connection_id="B", content="River", local_only=True)
    async with aiosqlite.connect(history.memory.memory_db_path) as db:
        await db.execute("""INSERT INTO experiences(experience_id,status,owner_id,user_label,user_note,
                      time_start,time_end,source_event_count,created_at,updated_at)
                      VALUES('trip','active','u1','Next Kyoto visit','Walk at dusk',1000,3000,2,1,1)""")
        await db.executemany("""INSERT INTO experience_members(experience_id,member_type,member_id,occurred_at,added_at)
                             VALUES('trip','event',?,?,1)""", [("train", 1000), ("song", 3000)])
        await db.commit()

    for query in ("Kyoto", "dusk", "Train"):
        for include_archived in (True, False):
            page = await history.find(query=query, start=1000, end=1001, source_type="browser",
                                      source_connection_id="A", include_archived=include_archived)
            assert page["experience_search"] == "available"
            assert [item["experience_id"] for item in page["experiences"]] == ["trip"]
            assert page["experiences"][0]["focus_event_id"] == ("train" if query == "Train" else None)
    for options in (dict(start=1001, end=3000), dict(start=3000, source_type="browser"),
                    dict(source_type="browser", source_connection_id="B"), dict(source_type="music", end=3000)):
        assert not (await history.find(query="Kyoto", **options))["experiences"]
    remote = PersonalHistory(history.memory, user_id="u1", client_id="paired")
    assert not (await remote.find(query="Kyoto", source_type="browser", include_archived=True))["experiences"]
    await add(history, "newer", 4000, content="Train")
    first = await history.find(query="Train", limit=1)
    assert first["next_cursor"] and not first["experiences"]
    page = await history.find(query="Train", limit=1, cursor=first["next_cursor"])
    assert [item["experience_id"] for item in page["experiences"]] == ["trip"]


async def test_lexical_and_semantic_passes_share_a_pinned_scope(history, monkeypatch):
    await add(history, "valid", 100, content="forest", source_connection_id="A")
    await add(history, "boundary", 101, content="forest", source_connection_id="A")
    await add(history, "other", 100, content="forest", source_connection_id="B")
    search = history.memory.l1.bm25_search

    async def after_pin(query, **kwargs):
        await add(history, "late", 100, content="forest", source_connection_id="A")
        hits = await search(query, **kwargs)
        assert [key for key, _ in hits] == ["valid"]
        return hits

    monkeypatch.setattr(history.memory.l1, "bm25_search", after_pin)
    result = await discover(history, query="forest", start=100, end=101, source_connection_id="A")
    assert [row["event"]["event_id"] for row in result["candidates"]] == ["valid"]


async def test_archive_merge_does_not_reopen_old_pages_for_every_active_page(history, monkeypatch):
    from magi.memory import history_scan

    monkeypatch.setattr(history_scan, "_PAGE_SIZE", 2)
    await add(history, "mid", 4.5)
    raw = await history.memory.l1.get_event("mid")
    await history.memory._archive_l1_event(raw, archived_at=time.time())
    await history.memory.l1.mark_deleted("mid")
    for i in range(8):
        await add(history, f"active-{i}", i + 1)
    original = history.memory.archives.search
    calls = []

    async def count(**kwargs):
        if kwargs.get("event_ids") is None:
            calls.append(kwargs["limit"])
        return await original(**kwargs)

    monkeypatch.setattr(history.memory.archives, "search", count)
    seen = []

    async def observe(rows, **kwargs):
        seen.extend(row["event_id"] for row in rows)
        return {}, None

    monkeypatch.setattr(history.memory.l1, "history_vectors", observe)
    result = await discover(history, query="京都", include_archived=True)
    assert len(calls) == 1
    assert len(result["candidates"]) == 9
    assert seen == ["active-7", "active-6", "active-5", "active-4", "mid",
                    "active-3", "active-2", "active-1", "active-0"]


async def test_archive_catalogue_change_during_search_invalidates_results(history, monkeypatch):
    from unittest.mock import AsyncMock

    await add(history, "active")
    monkeypatch.setattr(history.memory.archives, "history_revision", AsyncMock(side_effect=[b"before", b"after"]))
    with pytest.raises(HistoryChanged):
        await discover(history, query="京都", include_archived=True)


async def test_archive_directory_resolves_latest_before_filters_and_seeks_without_replay(history, monkeypatch):
    from magi.memory.archives import reader

    await add(history, "fixture")
    template = await history.memory.l1.get_event("fixture")
    await history.memory.l1.mark_deleted("fixture")
    now = time.time()
    await history.memory._archive_l1_events([
        {**template, "timestamp": i, "event_id": f"old-{i}"} for i in range(250)
    ], archived_at=now - 86400)
    await history.memory._archive_l1_event(
        {**template, "timestamp": 700, "event_id": "old-3", "user_id": "different"}, archived_at=now,
    )
    parsed = []
    original = reader._record

    def observe(layer, row, key, **options):
        parsed.append(row[key])
        return original(layer, row, key, **options)

    monkeypatch.setattr(reader, "_record", observe)
    results = []
    token = None
    while True:
        page = await history.find(include_archived=True, limit=99, cursor=token)
        assert page["coverage"] == "complete"
        results.extend(item["timestamp"] for item in page["events"])
        token = page["next_cursor"]
        if not token:
            break
    assert results == [i for i in reversed(range(250)) if i != 3]
    assert len(parsed) == 251
    parsed.clear()
    page = await history.find(include_archived=True, start=1, end=4)
    assert [row["timestamp"] for row in page["events"]] == [2, 1]
    assert parsed == ["old-2", "old-1"]
    await history.memory._archive_l1_event(
        {**template, "timestamp": 2, "event_id": "old-2", "content": "replacement"}, archived_at=now,
    )
    page = await history.find(include_archived=True, start=2, end=3)
    assert page["events"][0]["content"] == "replacement"


async def test_unreadable_newer_archive_cannot_resurrect_an_earlier_original(history):
    await add(history, "missing")
    template = await history.memory.l1.get_event("missing")
    await history.memory._archive_l1_event(template, archived_at=1600000000)
    await history.memory.l1.mark_deleted("missing")
    assert (await history.find(include_archived=True))["events"]
    (history.memory._archive_dir / "2026-01-02.db").write_bytes(b"broken")
    page = await history.find(include_archived=True)
    assert not page["events"] and page["coverage"] == "partial"


async def test_storage_placement_does_not_change_mixed_scope_lexical_ranking(history, monkeypatch):
    for index in range(16):
        await add(history, f"entry-{index}", 1000 + index, content="forest " + ("walk " * (index + 1)))
    await add(history, "local", 1018, content="forest forest forest", local_only=True)
    remote = PersonalHistory(history.memory, user_id="u1", client_id="paired")

    async def ranked():
        page = await discover(remote, query="forest", include_archived=True)
        assert page["coverage"] == "complete"
        return [(hit["event"]["event_id"], hit["reasons"]) for hit in page["candidates"]]

    before = await ranked()
    assert len(before) == 16 and all(key != "local" for key, _ in before)
    for key in ("entry-0", "entry-5", "entry-15", "local"):
        await history.memory._archive_l1_event(await history.memory.l1.get_event(key), archived_at=time.time())
        await history.memory.l1.mark_deleted(key)
    assert await ranked() == before
