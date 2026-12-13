"""Exercise real bounded L1 reads, including irregular civil dates and a running month."""

import json
from dataclasses import replace
from datetime import datetime
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from magi.memory.l1.overview_contracts import EventOverviewQuery
from magi.memory.personal_history import PersonalHistory
from magi.timeline import period_review
from magi.timeline.period_review import calendar_boundaries
from magi.timeline.period_samples import period_samples, sample_windows
from magi.timeline.viewport_builder import TimelineViewportBuilder
from memory.test_durable_forgetting import _build_memory, _event


@pytest.mark.parametrize(("month", "next_month", "hours"), [(3, 4, 23), (11, 12, 25)])
def test_month_samples_observe_dst_and_use_contiguous_bounded_requests(month, next_month, hours):
    zone = ZoneInfo("America/New_York")
    start = datetime(2026, month, 1, tzinfo=zone).timestamp()
    end = datetime(2026, next_month, 1, tzinfo=zone).timestamp()
    boundaries = tuple(calendar_boundaries(start, end, str(zone)))
    windows = sample_windows(boundaries, end, zone)
    assert hours * 3600 in {right - left for left, right in pairwise(boundaries)}
    assert windows[0][0][0] == start and windows[-1][0][-1] == end
    assert all(left[0][-1] == right[0][0] for left, right in pairwise(windows))
    for edges, days in windows:
        assert len(edges) == len(days) + 1 <= 33
        for day, (left, right) in zip(days, pairwise(edges), strict=True):
            assert boundaries[day] <= left < right <= boundaries[day + 1]
            assert datetime.fromtimestamp(left, zone).hour in (0, 12, 18)


async def test_cutoff_diverse_source_sampling_and_topic_evidence(tmp_path, monkeypatch):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    zone = ZoneInfo("Asia/Shanghai")
    start = datetime(2026, 12, 7, tzinfo=zone).timestamp()
    end = start + 7 * 86400
    cutoff = start + 86400 + 10 * 3600

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(cutoff, tz)

    monkeypatch.setattr(period_review, "datetime", Frozen)
    records = [
        ("river", 9, "chrome_history", "鸭川游记", "鸭川游记"),
        ("note", 19, "manual_entry", "你写下的", "鸭川边看书"),
        ("song", 20, "netease_music", "Evening song", "Evening song"),
        ("today", 32, "chrome_history", "New report", "New report"),
        ("later", 35, "calendar", "Future appointment", "Future appointment"),
        ("friday", 4 * 24 + 9, "calendar", "Future walk", "Future walk"),
    ]
    records += [(f"noise-{i}", 21 + i / 100, "chrome_history", "主页 / X", "") for i in range(8)]
    try:
        for key, hour, source, title, content in records:
            await memory.l1.store(
                replace(
                    _event(key, content=content or title, timestamp=start + hour * 3600),
                    user_id=CANONICAL_LOCAL_USER,
                    source=source,
                    metadata_json={"activity_snapshot": {"title": title, "summary": content}},
                )
            )
        spec = EventOverviewQuery(
            boundaries=(start, start + 86400, end),
            retrieval_scopes=tuple(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
        )
        for client_id in ("local-owner", "paired"):
            history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id=client_id)
            samples = await period_samples(
                memory.l1, history, spec, cutoff=cutoff, timezone=str(zone)
            )
            assert sum(row.count for row in samples.counts) == 12
            visible = {row.event_id for row in samples.previews}
            assert {"river", "note", "song", "today"} <= visible
            assert not {"later", "friday"} & visible
        owner = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
        builder = TimelineViewportBuilder(l1_store=memory.l1)
        page = await builder.build_viewport(
            scale="week", start=start, end=end, timezone=str(zone), history=owner
        )
        review = page["period_review"]
        assert len(review["periods"]) == 2
        assert review["periods"][0]["summary"] == "鸭川游记 · 鸭川边看书"
        assert review["reading"]["detail"]["title"] == "鸭川边看书"
        assert "主页 / X" not in json.dumps(page, ensure_ascii=False)
        l3 = SimpleNamespace(
            list_summaries_by_category=AsyncMock(
                return_value=[
                    dict(
                        summary_category="day",
                        period_start=start,
                        period_end=start + 86400,
                        content="鸭川游记",
                        key_topics=["鸭川"],
                        source_event_ids=["river", "song"],
                    ),
                    dict(
                        summary_category="week",
                        period_start=start,
                        period_end=end,
                        content="Future summary",
                        key_topics=["Future"],
                        source_event_ids=["friday"],
                    ),
                ]
            )
        )
        page = await TimelineViewportBuilder(l1_store=memory.l1, l3_store=l3).build_viewport(
            scale="month", start=start, end=end, timezone=str(zone), history=owner
        )
        review = page["period_review"]
        assert len(review["periods"]) == 1
        assert review["periods"][0]["summary"] == "鸭川游记 · New report"
        assert review["topics"][0]["source_types"] == ["chrome_history"]
        assert page["summary"]["event_count"] == 12
        assert all(item["source_type"] != "calendar" for item in page["source_mix"])
        assert "Future" not in json.dumps(page)
    finally:
        await memory.shutdown()
