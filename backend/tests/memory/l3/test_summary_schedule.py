"""Tests for L3 temporal summary scheduler registration."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from magi.memory.l3 import summary_schedule
from magi.scheduler.contracts import ScheduledExecutionResult, ScheduledTargetType
from magi.scheduler.service import SchedulerService


@pytest.mark.asyncio
async def test_overlapping_hour_and_day_summaries_both_run(tmp_path, ensure_db_schema):
    db_path = tmp_path / "scheduler.db"
    ensure_db_schema("scheduler", db_path)
    service = SchedulerService(db_path=db_path, runtime_dir=tmp_path)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def handle(context):
        if context.schedule.target_payload["period_type"] == "hour":
            entered.set()
            await release.wait()
        return ScheduledExecutionResult(success=True)

    await service.start()
    try:
        await summary_schedule.L3SummaryScheduleContrib().register_schedules(service)
        service.register_handler(ScheduledTargetType.MEMORY_L3_SUMMARY, handle)
        hourly = asyncio.create_task(service.execute_schedule(summary_schedule.SCHEDULE_ID_L3_HOUR))
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            day = await service.execute_schedule(summary_schedule.SCHEDULE_ID_L3_DAY)
            assert day.success
        finally:
            release.set()
            assert (await hourly).success
    finally:
        await service.stop()


class _FakeScheduler:
    def __init__(self) -> None:
        self.handlers: dict[ScheduledTargetType, Any] = {}
        self.intervals: list[dict[str, Any]] = []
        self.unscheduled: list[dict[str, Any]] = []

    def register_handler(self, target_type: ScheduledTargetType, handler: Any) -> None:
        self.handlers[target_type] = handler

    async def schedule_interval(self, **kwargs: Any) -> None:
        self.intervals.append(dict(kwargs))

    async def unschedule(self, schedule_id: str, **kwargs: Any) -> None:
        self.unscheduled.append({"schedule_id": schedule_id, **kwargs})


def _config_with_l3_enabled(enabled: bool) -> SimpleNamespace:
    return SimpleNamespace(
        agent=SimpleNamespace(
            memory=SimpleNamespace(
                l3=SimpleNamespace(enabled=enabled),
            ),
        ),
    )


@pytest.mark.asyncio
async def test_l3_summary_schedule_registers_month_period(monkeypatch: pytest.MonkeyPatch) -> None:
    scheduler = _FakeScheduler()
    contrib = summary_schedule.L3SummaryScheduleContrib()
    monkeypatch.setattr(summary_schedule, "get_config", lambda: _config_with_l3_enabled(True))

    async def _skip_activity_schedules(_scheduler: _FakeScheduler) -> None:
        return None

    monkeypatch.setattr(contrib, "_register_activity_schedules", _skip_activity_schedules)

    await contrib.register_schedules(scheduler)  # type: ignore[arg-type]

    assert scheduler.handlers[ScheduledTargetType.MEMORY_L3_SUMMARY] is summary_schedule.handle_l3_summary
    schedules_by_id = {item["schedule_id"]: item for item in scheduler.intervals}
    assert set(schedules_by_id) == {
        "memory-l3-summary:hour",
        "memory-l3-summary:day",
        "memory-l3-summary:week",
        "memory-l3-summary:month",
    }
    month = schedules_by_id["memory-l3-summary:month"]
    assert month["target_type"] is ScheduledTargetType.MEMORY_L3_SUMMARY
    assert all(row["target_key"] == row["schedule_id"] for row in scheduler.intervals)
    assert month["seconds"] == 30 * 24 * 60 * 60
    assert month["target_payload"] == {"period_type": "month"}
    assert {
        item["target_payload"]["period_type"]: item["seconds"]
        for item in scheduler.intervals
    } == {"hour": 3600, "day": 86400, "week": 604800, "month": 2592000}


@pytest.mark.asyncio
async def test_l3_summary_schedule_writes_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schedules are always written so runtime toggling of l3.enabled takes effect.

    Disabled-state skipping is the handler's responsibility, verified separately.
    """
    scheduler = _FakeScheduler()
    contrib = summary_schedule.L3SummaryScheduleContrib()
    monkeypatch.setattr(summary_schedule, "get_config", lambda: _config_with_l3_enabled(False))

    async def _skip_activity_schedules(_scheduler: _FakeScheduler) -> None:
        return None

    monkeypatch.setattr(contrib, "_register_activity_schedules", _skip_activity_schedules)

    await contrib.register_schedules(scheduler)  # type: ignore[arg-type]

    schedule_ids = {item["schedule_id"] for item in scheduler.intervals}
    assert schedule_ids == {
        "memory-l3-summary:hour",
        "memory-l3-summary:day",
        "memory-l3-summary:week",
        "memory-l3-summary:month",
    }
    assert scheduler.unscheduled == []


@pytest.mark.asyncio
async def test_handle_l3_summary_skips_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock, AsyncMock

    generate = AsyncMock()
    resolve = Mock(return_value=SimpleNamespace(generate_summary=generate))
    monkeypatch.setattr(summary_schedule, "get_unified_memory", resolve)
    monkeypatch.setattr(summary_schedule, "get_config", lambda: _config_with_l3_enabled(False))

    schedule = SimpleNamespace(target_payload={"period_type": "hour"})
    context = SimpleNamespace(schedule=schedule)
    result = await summary_schedule.handle_l3_summary(context)  # type: ignore[arg-type]

    assert result.success is True
    assert result.message == "l3_disabled_skip"

    resolve.assert_not_called()
    generate.assert_not_called()


@pytest.mark.asyncio
async def test_l3_summary_schedule_unregisters_month_period() -> None:
    scheduler = _FakeScheduler()
    contrib = summary_schedule.L3SummaryScheduleContrib()
    contrib._activity_schedule_ids = ["memory-l3-activity:chrome_history:month"]

    await contrib.unregister_schedules(scheduler)  # type: ignore[arg-type]

    unscheduled_ids = [item["schedule_id"] for item in scheduler.unscheduled]
    assert "memory-l3-summary:month" in unscheduled_ids
    assert "memory-l3-activity:chrome_history:month" in unscheduled_ids
    assert contrib._activity_schedule_ids == []
