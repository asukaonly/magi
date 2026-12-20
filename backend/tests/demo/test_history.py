"""The sample uses real L1 history, with no assistant or editorial evidence."""

from datetime import datetime
from pathlib import Path

import pytest

from magi.demo.content import load_edition
from magi.demo.history import open_history
from magi.memory.personal_history import HistoryChanged, PersonalHistory


async def test_edition_originals_are_local_and_exclude_context(tmp_path: Path) -> None:
    records = load_edition().records
    by_id = {r["id"]: r for r in records}
    replies = {r["id"] for r in records if r.get("role") == "assistant"}
    by_id["1124-1652"]["shot"] = {"setting": "editorial-location", "brief": "editorial-brief"}
    async with open_history(tmp_path, records) as history:
        originals = {r["event_id"]: r for r in await history.originals(list(by_id))}
        assert len(replies) == 60
        assert len(originals) == 1140
        assert set(originals) == by_id.keys() - replies
        assert all(r["metadata_json"]["local_only"] for r in originals.values())
        assert all(r["embedding_status"] == "disabled" for r in originals.values())
        assert not any(r["cognition_eligible"] for r in originals.values())
        assert originals["1124-1038"]["author_type"] == "user"
        assert originals["1124-1035"]["evidence_class"] == "external_observation"
        assert (
            originals["1124-1035"]["metadata_json"]["_temporal"]["calendar_timezone_id"]
            == "Asia/Tokyo"
        )
        plan = originals["1115-1033"]
        assert plan["timestamp"] == datetime.fromisoformat("2025-11-15T10:33:00+08:00").timestamp()
        assert plan["metadata_json"]["start"] == "2025-11-22T12:00+09:00"
        assert plan["metadata_json"]["_temporal"]["calendar_timezone_id"] == "Asia/Shanghai"
        photo = originals["1124-1652"]
        assert not photo["content"] and "place" not in photo["metadata_json"]
        assert "editorial-" not in str(photo)
        assert await history.page(query="editorial-") == ([], None, False)
        assert await history.page(query="这条消息就当那一张吧") == ([], None, False)
        assert not await history.originals(list(replies), include_archived=True)
        paired = PersonalHistory(history.memory, user_id=history.user_id, client_id="paired")
        assert not await paired.originals(["1124-1038", "1124-1035"])


async def test_history_queries_preserve_order_dates_sources_and_generation(tmp_path: Path) -> None:
    records = load_edition().records
    async with open_history(tmp_path, records) as history:
        page, token, partial = await history.page(query="花の塔", source_type="music", limit=2)
        assert token and not partial
        assert [r["event_id"] for r in page] == ["1210-2135", "1210-1814"]
        rest, end, partial = await history.page(
            query="花の塔", source_type="music", limit=2, cursor=token
        )
        assert not end and not partial
        assert [r["event_id"] for r in rest] == ["1203-0817", "1124-1035"]
        result = await history.find(
            query="PHOTO-MAP",
            source_type="git",
            include_archived=True,
            start=datetime.fromisoformat("2025-12-16T22:24:00+08:00").timestamp(),
            end=datetime.fromisoformat("2025-12-18T22:37:00+08:00").timestamp(),
        )
        assert [r["event_id"] for r in result["events"]] == ["1217-2156", "1216-2224"]
        assert all(r["match"] == "content" for r in result["events"])
        assert result["coverage"] == "complete"
        chat, _, _ = await history.page(query="洗衣机叫", source_type="chat")
        assert [r["event_id"] for r in chat] == ["1210-2139"]

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    async with open_history(fresh, records) as current:
        with pytest.raises(HistoryChanged):
            await current.page(query="花の塔", source_type="music", limit=2, cursor=token)


async def test_history_cannot_open_existing_memory_directory(tmp_path: Path) -> None:
    existing = tmp_path / "memory"
    existing.mkdir()
    sentinel = existing / "l1_events.db"
    sentinel.write_bytes(b"not a sample")
    with pytest.raises(FileExistsError):
        async with open_history(tmp_path, []):
            pytest.fail("Existing memory directories must never be used")
    assert sentinel.read_bytes() == b"not a sample"
    assert list(existing.iterdir()) == [sentinel]
