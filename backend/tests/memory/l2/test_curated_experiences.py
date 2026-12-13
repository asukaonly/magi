"""Confirm only explicit original selections, with revision and retry protection."""

import asyncio

import pytest

from magi.memory.application_errors import MemoryApplicationError
from magi.memory.l2.experiences.curation_drafts import DraftStore

pytestmark = pytest.mark.asyncio


async def create(store: DraftStore, times: dict[str, float]) -> str:
    key = await store.create_draft("open", {"event_ids": list(times)}, times)
    draft = await store.read_draft(key)
    await store.edit(key, draft["revision"], {"title": "A", "user_note": "Work"}, times)
    draft = await store.read_draft(key)
    return await store.confirm(key, draft["revision"], "save", times)


async def change(store, key, request_id, action, **values):
    item = await store.read(key, hidden=True)
    await store.apply(
        key=key,
        request_id=request_id,
        command={
            "expected_structure_revision": item["structure_revision"],
            "expected_decision_revision": item["decision_revision"],
            "action": action,
            **values,
        },
        times={"a": 1, "b": 2},
    )


async def test_confirmation_is_atomic_owned_and_retry_safe(l2_store_with_schema):
    store = DraftStore(l2_store_with_schema.db_path, "alice")
    times = {"a": 2, "b": 1}
    key = await store.create_draft("create", {}, times)
    first = await store.read_draft(key)
    with pytest.raises(MemoryApplicationError):
        await DraftStore(store.path, "bob").read_draft(key)
    with pytest.raises(MemoryApplicationError):
        await store.edit(key, first["revision"], {"event_ids": ["x"]}, {"x": 3})
    await store.edit(key, first["revision"], {"event_ids": ["b"]}, times)
    current = await store.read_draft(key)
    assert current["offered"] == ["b", "a"]
    with pytest.raises(MemoryApplicationError, match="changed"):
        await store.confirm(key, first["revision"], "save", times)
    with pytest.raises(MemoryApplicationError):
        await store.confirm(key, current["revision"], "save", {})
    result = await asyncio.gather(
        *(store.confirm(key, current["revision"], "save", times) for _ in range(2))
    )
    assert result[0] == result[1]
    assert await store.completed(key, current["revision"], "save") == result[0]
    assert (await store.read(result[0]))["source_event_ids"] == ["b"]
    with pytest.raises(MemoryApplicationError):
        await store.confirm("different", current["revision"], "save", times)
    with pytest.raises(MemoryApplicationError):
        await store.read_draft(key)


async def test_annotation_conflicts_and_membership_decisions(l2_store_with_schema):
    store = DraftStore(l2_store_with_schema.db_path, "user")
    key = await create(store, {"a": 1, "b": 2})
    item = await store.read(key)
    with pytest.raises(MemoryApplicationError) as missing:
        await store.annotate(key, None, {"user_note": "missing version"})
    assert missing.value.reason == "precondition_required"
    results = await asyncio.gather(
        *(
            store.annotate(key, item["annotation_revision"], {"user_note": n})
            for n in ("Work A", "Work B")
        ),
        return_exceptions=True,
    )
    assert (
        len(
            [r for r in results if isinstance(r, MemoryApplicationError) and r.reason == "conflict"]
        )
        == 1
    )
    chapter = {"chapter_id": "one", "title": "Plan", "event_ids": ["a"]}
    with pytest.raises(MemoryApplicationError):
        await change(
            store, key, "chap", "chapters", chapters=[chapter, {**chapter, "chapter_id": "two"}]
        )
    await change(store, key, "chap", "chapters", chapters=[chapter])
    await change(store, key, "remove", "remove", event_ids=["b"])
    item = await store.read(key)
    assert (
        item["user_note"].startswith("Work")
        and item["time_end"] == 1
        and len(item["chapters"]) == 1
    )
    assert item["excluded_event_ids"] == ["b"]
    with pytest.raises(MemoryApplicationError):
        await change(store, key, "add", "add", event_ids=["b"])
    await change(store, key, "restore", "restore", event_ids=["b"])
    await change(store, key, "hide", "hide")
    with pytest.raises(MemoryApplicationError):
        await store.read(key)
    await change(store, key, "unhide", "unhide")
    assert (await store.read(key))["source_event_ids"] == ["a", "b"]
    await change(store, key, "forget", "delete", confirmed=True)
    with pytest.raises(MemoryApplicationError):
        await store.read(key, hidden=True)


async def test_continuation_requires_unchanged_target_and_keeps_annotations(l2_store_with_schema):
    store = DraftStore(l2_store_with_schema.db_path, "user")
    key = await create(store, {"a": 1})
    draft = await store.create_draft("join", {"target_experience_id": key}, {"b": 2})
    revision = (await store.read_draft(draft))["revision"]
    await change(store, key, "done", "complete")
    await change(store, key, "start", "reopen")
    with pytest.raises(MemoryApplicationError):
        await store.confirm(draft, revision, "again", {"b": 2})
    await store.edit(draft, revision, {"target_experience_id": key}, {"b": 2})
    revision = (await store.read_draft(draft))["revision"]
    assert await store.confirm(draft, revision, "again", {"b": 2}) == key
    item = await store.read(key)
    assert item["source_event_ids"] == ["a", "b"] and item["user_note"] == "Work"


async def test_draft_revision_survives_json_round_trip_and_clock_stalls(
    l2_store_with_schema, monkeypatch
):
    from types import SimpleNamespace
    import json
    from magi.memory.l2.experiences import curation_drafts

    store = DraftStore(l2_store_with_schema.db_path, "user")
    monkeypatch.setattr(curation_drafts, "time", SimpleNamespace(time=lambda: 1701001020.4306827))
    key = await store.create_draft("open", {}, {"one": 1})
    previous = (await store.read_draft(key))["revision"]
    for index in range(4):
        assert isinstance(previous, int) and previous < 2**53
        await store.edit(key, json.loads(json.dumps(previous)), {"title": str(index)}, {"one": 1})
        current = (await store.read_draft(key))["revision"]
        assert current == previous + 1
        previous = current


async def test_manual_chapter_survives_exclude_restart_restore_and_forget(l2_store_with_schema):
    store = DraftStore(l2_store_with_schema.db_path, "user")
    key = await create(store, {"a": 1, "b": 2})
    chapter = {"chapter_id": "walk", "title": "My walk", "event_ids": ["a", "b"]}
    await change(store, key, "group", "chapters", chapters=[chapter])
    await change(store, key, "exclude", "remove", event_ids=["a"])
    reopened = DraftStore(store.path, store.owner)
    remaining, = (await reopened.read(key))["chapters"]
    assert remaining["title"] == "My walk" and remaining["event_ids"] == ["b"]
    await change(reopened, key, "restore", "restore", event_ids=["a"])
    restored, = (await reopened.read(key))["chapters"]
    assert restored["chapter_id"] == "walk" and restored["event_ids"] == ["a", "b"]
    await l2_store_with_schema.forget_source_events(["a"], reason="withdraw")
    kept, = (await reopened.read(key))["chapters"]
    assert kept["event_ids"] == ["b"] and kept["title"] == "My walk"
    with pytest.raises(MemoryApplicationError):
        await change(reopened, key, "stale", "restore", event_ids=["a"])


async def test_restore_cannot_recreate_a_removed_chapter(l2_store_with_schema):
    store = DraftStore(l2_store_with_schema.db_path, "user")
    key = await create(store, {"a": 1, "b": 2})
    chapter = {"chapter_id": "walk", "title": "My walk", "event_ids": ["a", "b"]}
    await change(store, key, "group", "chapters", chapters=[chapter])
    await change(store, key, "exclude", "remove", event_ids=["b"])
    await change(store, key, "clear", "chapters", chapters=[])
    await change(store, key, "replace", "chapters", chapters=[dict(chapter, event_ids=["a"])])
    await change(store, key, "restore", "restore", event_ids=["b"])
    kept, = (await store.read(key))["chapters"]
    assert kept["event_ids"] == ["a"]
    await change(store, key, "last", "remove", event_ids=["a"])
    assert (await store.read(key))["chapters"] == []
