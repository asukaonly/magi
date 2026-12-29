"""Local diary sources and recording model for cross-layer tests."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
from datetime import date

from magi.config.memory_models import PrivacyFilterSettings
from magi.identity import CANONICAL_LOCAL_USER
from magi.memory.model_egress import MemoryModelEgress
from magi.timeline.narrative.orchestrator import DiaryNarrativeOrchestrator
from magi.timeline.narrative.output_schema import DiaryNarrativeOutput, DiarySliceNarrative
from magi.timeline.narrative.scheduler_contrib import _diary_windows
from memory.test_durable_forgetting import _event

WINDOW = _diary_windows(date(2025, 5, 10), 1)[0]
DAY = dict(
    scale="day", period_start=WINDOW.period_start, period_end=WINDOW.period_end, insight_key=WINDOW.insight_key,
)


class Recorder:
    def __init__(self):
        self.calls = []

    def bind(self):
        return nullcontext(MemoryModelEgress(is_local=True, settings=PrivacyFilterSettings()))

    def check_recipient(self):
        pass

    async def generate(self, **kwargs):
        self.calls.append(kwargs)
        prose = " ".join(text for texts in kwargs["evidence"].excerpts.values() for text in texts)
        # Every slice can repeat any part of the shared prompt.
        return DiaryNarrativeOutput(
            essence_prose=prose,
            slices=[DiarySliceNarrative(ep["episode_id"], prose, prose) for ep in kwargs["evidence"].episodes],
        )


def diary(memory, client):
    return DiaryNarrativeOrchestrator(memory_boundary=memory, llm_client=client)


async def add_event(memory, key, text, *, offset=100, **changes):
    event = replace(
        _event(key, timestamp=WINDOW.period_start + offset, content=text, turn_id=key),
        user_id=CANONICAL_LOCAL_USER,
        **changes,
    )
    await memory.l1.store(event)
    return event.event_id


async def add_episode(memory, key, *event_ids):
    await memory.l2.create_episode(
        episode_id=key, status="active", time_start=WINDOW.period_start, time_end=WINDOW.period_end,
    )
    await memory.l2.add_episode_events(episode_id=key, event_ids=list(event_ids))


async def viewport(timeline):
    return await timeline.get_viewport(
        scale="day", start=WINDOW.period_start, end=WINDOW.period_end, locale="zh-CN", timezone="Asia/Shanghai",
    )
