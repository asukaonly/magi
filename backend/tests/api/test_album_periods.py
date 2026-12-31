"""Calendar and rolling reads through the product router and governed L1 repository."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from _shared.album import album as album
from _shared.album_sources import ZONE, instant, song
from _shared.memory_model_transport import summary_transport
from magi.api.routers import timeline_album
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.period_originals import ReviewPeriod, read_source_period
from magi.memory.personal_history import PersonalHistory
from magi.timeline.album import reading
from memory.test_durable_forgetting import _event


@pytest.mark.parametrize(
    "today,hours",
    [(date(2024, 3, 20), 719), (date(2024, 11, 9), 721), (date(2025, 1, 4), 720)],
)
def test_recent_period_counts_local_dates(today: date, hours: int) -> None:
    zone = ZoneInfo("America/New_York")
    period = ReviewPeriod.recent(today, zone)
    assert datetime.fromtimestamp(period.start, zone).date() == today - timedelta(days=29)
    assert datetime.fromtimestamp(period.end, zone).date() == today + timedelta(days=1)
    assert (period.end - period.start) / 3600 == hours
    assert period.current(period.end - 1)
    assert not period.current(period.end)
    assert not period.current(period.start)


def test_february_and_arbitrary_half_open_periods() -> None:
    feb = ReviewPeriod.month(date(2024, 2, 29), ZONE)
    assert feb == ReviewPeriod.between(date(2024, 2, 1), date(2024, 3, 1), ZONE)
    assert feb.current(feb.end + 86400)
    with pytest.raises(ValueError):
        ReviewPeriod.between(date(2024, 1, 1), date(2024, 1, 1), ZONE)


async def test_source_reader_honors_connection_cutoff_and_seals(album):
    from magi.memory.seal_store import SealStore

    _, memory = album
    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    interval = ReviewPeriod.between(date(2024, 6, 29), date(2024, 7, 4), ZONE)
    for key, ts, connection in [
        ("before", interval.start - 1, "one"),
        ("start", interval.start, "one"),
        ("hidden", instant(1), "one"),
        ("elsewhere", instant(1), "two"),
        ("last", instant(2) - 1, "one"),
        ("cutoff", instant(2), "one"),
        ("stop", interval.end, "one"),
    ]:
        await memory.l1.store(song(key, ts, key, connection=connection))
    await SealStore(history).seal("hidden")
    rows = []
    coverage = await read_source_period(
        history,
        interval,
        source="netease_music",
        connection="one",
        pages=4,
        cutoff=instant(2),
        consume=rows.append,
    )
    assert coverage.scanned == 2 and not coverage.partial
    assert {row["event_id"] for row in rows} == {"start", "last"}


async def test_recent_album_excludes_tomorrow_and_rejects_stale_approvals(album, monkeypatch):
    client, memory = album
    now = instant(20)
    clock = SimpleNamespace(time=lambda: now)
    monkeypatch.setattr(timeline_album, "time", clock)
    monkeypatch.setattr(reading, "time", clock)
    body = {"timezone": str(ZONE), "recent_through": "2024-07-20", "include_chat": True}
    period = ReviewPeriod.recent(date(2024, 7, 20), ZONE)
    for key, ts in [("start", period.start), ("old", period.start - 1), ("later", now + 1)]:
        await memory.l1.store(
            replace(
                _event(key, timestamp=ts, turn_id=key, message_id=key, content="Remember " + key),
                user_id=CANONICAL_LOCAL_USER,
            )
        )
    answer = await client.post("album", json=body)
    assert answer.status_code == 200
    assert (answer.json()["start"], answer.json()["end"]) == (period.start, period.end)
    keys = {item["event_id"] for item in answer.json()["items"]}
    assert "start" in keys and "old" not in keys and "later" not in keys
    for changes in [
        {"month": "2024-07"},
        {"recent_through": "2024-07-19"},
        {"recent_through": "2024-02-30"},
        {"compare_history": True},
        {"import_job_id": "one"},
        {"timezone": "missing/zone"},
        {"recent_through": None},
    ]:
        assert (await client.post("album", json={**body, **changes})).status_code == 422
    async with summary_transport() as (pool, requests):
        memory.scenario_llm_pool = pool
        offer = (await client.post("album", json=dict(body, intent="prepare"))).json()["offer"]
        now = period.end
        command = dict(body, intent="select", token=offer["token"])
        assert (await client.post("album", json=command)).status_code == 422
        command["recent_through"] = "2024-07-21"
        assert (await client.post("album", json=command)).status_code == 409
        assert not requests
