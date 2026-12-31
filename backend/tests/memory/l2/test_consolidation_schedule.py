"""Tests for the independent L2 episode consolidation schedule."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from magi.config.memory_models import MemoryL2Settings
from magi.scheduler.contracts import ScheduledTargetType


def _make_dummy_context() -> Any:
    return MagicMock()


def _build_config(
    *,
    l2_enabled: bool = True,
    consolidation_enabled: bool = True,
) -> Any:
    l2_cfg = MemoryL2Settings(
        enabled=l2_enabled,
        consolidation_enabled=consolidation_enabled,
    )
    memory_cfg = SimpleNamespace(l2=l2_cfg)
    return SimpleNamespace(agent=SimpleNamespace(memory=memory_cfg))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "interval,expected", [(None, 86_400.0), (123.0, 123.0)], ids=["default", "override"]
)
async def test_l2_consolidation_contrib_registers_handler_and_schedule(interval, expected):
    """The consolidation contrib wires the handler and configured interval."""
    from magi.memory.l2.consolidation_schedule import (
        L2ConsolidationScheduleContrib,
        SCHEDULE_ID_L2_CONSOLIDATE,
        TARGET_KEY_L2_CONSOLIDATE,
        handle_l2_consolidation,
    )

    registered_handlers: dict[ScheduledTargetType, Any] = {}
    scheduled_intervals: list[dict[str, Any]] = []

    class FakeScheduler:
        def register_handler(self, target_type, handler):
            registered_handlers[target_type] = handler

        async def schedule_interval(
            self, *, schedule_id, target_type, target_key, seconds, target_payload
        ):
            scheduled_intervals.append(
                {
                    "schedule_id": schedule_id,
                    "target_type": target_type,
                    "target_key": target_key,
                    "seconds": seconds,
                }
            )

        async def unschedule(self, schedule_id, *, target_type, target_key):
            pass

    l2_cfg = MemoryL2Settings()
    if interval is not None:
        l2_cfg.consolidation_interval_seconds = interval
    cfg_mock = SimpleNamespace(agent=SimpleNamespace(memory=SimpleNamespace(l2=l2_cfg)))

    contrib = L2ConsolidationScheduleContrib()
    with patch("magi.memory.l2.consolidation_schedule.get_config", return_value=cfg_mock):
        await contrib.register_schedules(FakeScheduler())

    assert registered_handlers[ScheduledTargetType.MEMORY_L2_CONSOLIDATE] is handle_l2_consolidation
    assert len(scheduled_intervals) == 1
    si = scheduled_intervals[0]
    assert si["schedule_id"] == SCHEDULE_ID_L2_CONSOLIDATE
    assert si["target_type"] == ScheduledTargetType.MEMORY_L2_CONSOLIDATE
    assert si["target_key"] == TARGET_KEY_L2_CONSOLIDATE
    assert si["seconds"] == expected


@pytest.mark.asyncio
async def test_consolidation_handler_generates_only_episode_summaries():
    """Background episode processing leaves curated experiences alone."""
    from magi.memory.l2.episode_formation import EpisodeConsolidationStats
    from magi.memory.l2.consolidation_schedule import handle_l2_consolidation

    l2_store = MagicMock()
    l2_store.list_episodes = AsyncMock(return_value=[{"episode_id": "ep-deferred"}])
    l1_store = MagicMock()
    l3_store = MagicMock()
    l3_store.generate_missing_episodic_summaries = AsyncMock(
        return_value={"generated": 2, "errors": ["ep-b: timeout"]}
    )
    pipeline_mock = MagicMock()
    pipeline_mock.cognition_store = l2_store

    unified_mock = MagicMock()
    unified_mock.l2 = l2_store
    unified_mock.l2_pipeline = pipeline_mock
    unified_mock.l1 = l1_store
    unified_mock.l3 = l3_store
    unified_mock.scenario_llm_pool = object()

    consolidation_stats = EpisodeConsolidationStats(promoted=2)
    consolidation_stats.promoted_episode_ids = ["ep-a", "ep-b"]
    consolidate_mock = AsyncMock(return_value=consolidation_stats)
    with (
        patch(
            "magi.memory.l2.consolidation_schedule.get_unified_memory", return_value=unified_mock
        ),
        patch("magi.memory.l2.consolidation_schedule.get_config", return_value=_build_config()),
        patch("magi.memory.l2.episode_formation.consolidate_episodes", new=consolidate_mock),
    ):
        result = await handle_l2_consolidation(_make_dummy_context())

    assert result.success is False
    assert result.message == "consolidation_partial_failure"
    assert result.stats["episodic_summary_errors"] == ["ep-b: timeout"]
    assert result.stats["duration_seconds"] >= 0
    consolidate_mock.assert_awaited_once_with(l2_store)
    l2_store.list_experiences.assert_not_called()
    l2_store.create_experience.assert_not_called()
    l3_store.generate_missing_episodic_summaries.assert_awaited_once()
    call_kwargs = l3_store.generate_missing_episodic_summaries.await_args.kwargs
    assert call_kwargs["l1_store"] is l1_store
    assert call_kwargs["l2_store"] is l2_store
    assert call_kwargs["episode_ids"] == ["ep-a", "ep-b", "ep-deferred"]
    l3_store.generate_experience_summary.assert_not_called()
    assert result.stats["episodes_promoted"] == 2
    assert result.stats["episodic_summaries_generated"] == 2
    assert not any("experience" in key for key in result.stats)


@pytest.mark.asyncio
async def test_consolidation_handler_respects_config_gate():
    from magi.memory.l2.consolidation_schedule import handle_l2_consolidation

    with (
        patch(
            "magi.memory.l2.consolidation_schedule.get_config",
            return_value=_build_config(consolidation_enabled=False),
        ),
        patch(
            "magi.memory.l2.consolidation_schedule.get_unified_memory", return_value=MagicMock()
        ) as resolve_memory,
    ):
        result = await handle_l2_consolidation(MagicMock())
    assert result.success is True
    assert result.message == "l2_consolidation_disabled_skip"
    resolve_memory.assert_not_called()


@pytest.mark.asyncio
async def test_scheduled_backfill_resumes_without_new_promotions(tmp_path):
    from magi.memory.l2.consolidation_schedule import (
        _generate_episodic_summaries, _L2ConsolidationStores,
    )
    from magi.memory.l3.summary_store import L3SummaryStore

    episodes = [{"episode_id": f"ep-{index}", "status": "active", "label": "Saved", "summary": "Saved"}
                for index in range(10)]
    l2 = MagicMock(
        list_episodes=AsyncMock(return_value=episodes),
        get_episode=AsyncMock(side_effect=lambda **kwargs: next(row for row in episodes if row["episode_id"] == kwargs["episode_id"])),
        list_episode_events=AsyncMock(return_value=[{"event_id": "source"}]),
    )
    l3 = L3SummaryStore(db_path=str(tmp_path / "memory.db"), vector_enabled=False)
    completed = {}
    async def generate(**kwargs):
        key = kwargs["episode"]["episode_id"]
        completed[key] = {"summary_id": key}
        return completed[key]
    l3.get_episodic_summary_by_episode_id = AsyncMock(side_effect=lambda key: completed.get(key))
    l3.generate_episodic_summary = AsyncMock(side_effect=generate)
    stores = _L2ConsolidationStores(unified=None, cognition_store=l2, l1_store=MagicMock(), l3_store=l3)
    first = await _generate_episodic_summaries(stores=stores, promoted_episode_ids=[])
    assert (first.generated, first.attempted, first.deferred) == (8, 8, 2)
    second = await _generate_episodic_summaries(stores=stores, promoted_episode_ids=[])
    assert (second.generated, second.attempted, second.deferred) == (2, 2, 0)
    assert l3.generate_episodic_summary.await_count == 10


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "summary_result,expect_rescheduled",
    [
        ({"generated": 8, "attempted": 8, "deferred": 4, "errors": []}, True),
        ({"generated": 0, "attempted": 8, "deferred": 4, "errors": ["boom"]}, False),
        ({"generated": 3, "attempted": 3, "deferred": 0, "errors": []}, False),
    ],
)
async def test_consolidation_handler_schedules_followup_only_on_deferred_progress(
    summary_result, expect_rescheduled
):
    from magi.memory.l2.consolidation_schedule import handle_l2_consolidation
    from magi.memory.l2.episode_formation import EpisodeConsolidationStats

    l2_store = MagicMock()
    l2_store.list_episodes = AsyncMock(return_value=[{"episode_id": "ep-1"}])
    l3_store = MagicMock()
    l3_store.generate_missing_episodic_summaries = AsyncMock(return_value=summary_result)
    unified_mock = MagicMock()
    unified_mock.l2 = l2_store
    unified_mock.l2_pipeline = MagicMock(cognition_store=l2_store)
    unified_mock.l1 = MagicMock()
    unified_mock.l3 = l3_store

    fake_scheduler = MagicMock()
    fake_scheduler.schedule_once_earliest = AsyncMock()

    with (
        patch(
            "magi.memory.l2.consolidation_schedule.get_unified_memory", return_value=unified_mock
        ),
        patch("magi.memory.l2.consolidation_schedule.get_config", return_value=_build_config()),
        patch(
            "magi.memory.l2.episode_formation.consolidate_episodes",
            new=AsyncMock(return_value=EpisodeConsolidationStats(promoted=1)),
        ),
        patch(
            "magi.scheduler.service._get_scheduler_service",
            return_value=fake_scheduler,
        ),
    ):
        await handle_l2_consolidation(_make_dummy_context())

    if expect_rescheduled:
        fake_scheduler.schedule_once_earliest.assert_awaited_once()
        kwargs = fake_scheduler.schedule_once_earliest.await_args.kwargs
        assert kwargs["target_payload"] == {"reason": "episodic_summary_backfill"}
    else:
        fake_scheduler.schedule_once_earliest.assert_not_called()
